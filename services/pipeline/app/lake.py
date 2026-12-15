"""Lưu trữ lakehouse: bảng Delta + file JSON (manifest, lineage, contract, quarantine).

Cùng một lớp chạy trên MinIO (s3://lake) lúc chạy thật và trên thư mục cục bộ khi test.
"""
import json
import time
import uuid
from datetime import datetime, timezone

import pyarrow as pa
import pyarrow.fs as pafs
from deltalake import DeltaTable, write_deltalake
from deltalake.exceptions import TableNotFoundError


class Lake:
    def __init__(self, root, storage_options=None, fs=None, json_root=None):
        self.root = root.rstrip("/")            # s3://lake  hoặc  /tmp/x
        self.so = storage_options or {}
        self.fs = fs or pafs.LocalFileSystem()
        self.json_root = (json_root or root).rstrip("/")  # lake  hoặc  /tmp/x (pyarrow fs không có scheme)

    @classmethod
    def s3(cls, endpoint, access_key, secret_key, bucket):
        so = {"AWS_ACCESS_KEY_ID": access_key, "AWS_SECRET_ACCESS_KEY": secret_key, "AWS_ENDPOINT_URL": endpoint,
              "AWS_REGION": "us-east-1", "AWS_ALLOW_HTTP": "true",
              # chỉ an toàn vì mỗi bảng có đúng một writer (pipeline đơn, Airflow max_active_runs=1)
              "AWS_S3_ALLOW_UNSAFE_RENAME": "true"}
        scheme, host = endpoint.split("://", 1)
        fs = pafs.S3FileSystem(access_key=access_key, secret_key=secret_key, endpoint_override=host,
                               scheme=scheme, region="us-east-1")
        return cls(f"s3://{bucket}", so, fs, bucket)

    # ---- Delta
    def _dt(self, name, version=None):
        try:
            return DeltaTable(f"{self.root}/{name}", version=version, storage_options=self.so)
        except TableNotFoundError:
            return None

    def read(self, name, version=None):
        dt = self._dt(name, version)
        return dt.to_pyarrow_table() if dt else None

    def version(self, name):
        dt = self._dt(name)
        return dt.version() if dt else None

    def write(self, name, table: pa.Table, mode):
        uri = f"{self.root}/{name}"
        if table.num_rows == 0:  # write_deltalake từ chối dữ liệu rỗng: tạo/ghi đè bảng rỗng bằng create
            DeltaTable.create(uri, schema=table.schema, mode="overwrite" if mode == "overwrite" else "ignore",
                              storage_options=self.so)
        else:
            write_deltalake(uri, table, mode=mode, storage_options=self.so,
                            schema_mode="overwrite" if mode == "overwrite" else None)
        return self.version(name)

    # ---- JSON
    def _path(self, key):
        return f"{self.json_root}/{key}"

    def put_json(self, key, obj):
        path = self._path(key)
        if isinstance(self.fs, pafs.LocalFileSystem):
            self.fs.create_dir(path.rsplit("/", 1)[0], recursive=True)
        with self.fs.open_output_stream(path) as f:
            f.write(json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"))

    def get_json(self, key):
        try:
            with self.fs.open_input_stream(self._path(key)) as f:
                return json.loads(f.read())
        except (FileNotFoundError, OSError):
            return None

    def list_json(self, prefix):
        try:
            infos = self.fs.get_file_info(pafs.FileSelector(self._path(prefix), recursive=True))
        except (FileNotFoundError, OSError):
            return []
        root = self.json_root + "/"
        return sorted(i.path[len(root):] for i in infos if i.type == pafs.FileType.File and i.path.endswith(".json"))


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def stamp():
    """Khóa file sắp theo thời gian: 20261215/1734251234567."""
    t = time.time()
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y%m%d"), f"{int(t * 1000):013d}"


def lineage(lake, step, run_id, event_type, outputs=None, error=None):
    """Ghi một OpenLineage RunEvent vào lineage/YYYYMMDD/."""
    day, ts = stamp()
    event = {
        "eventType": event_type, "eventTime": now_iso(),
        "producer": "https://github.com/vin-day28/pipeline", "schemaURL": "https://openlineage.io/spec/2-0-2/OpenLineage.json#/$defs/RunEvent",
        "run": {"runId": str(uuid.uuid5(uuid.NAMESPACE_URL, f"vin-day28/{run_id}/{step}")),
                "facets": {"airflow_run_id": run_id}},
        "job": {"namespace": "vin-day28", "name": step},
        "outputs": [{"namespace": "s3://lake", "name": n,
                     "facets": {"outputStatistics": {"rowCount": rows}}} for n, rows in (outputs or {}).items()],
    }
    if error:
        event["run"]["facets"]["errorMessage"] = {"message": error[:500]}
    lake.put_json(f"lineage/{day}/{ts}-{step}-{event_type}.json", event)
