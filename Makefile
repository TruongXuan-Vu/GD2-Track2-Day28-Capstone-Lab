PYTHON ?= $(shell command -v python3 >/dev/null 2>&1 && echo python3 || echo python)
STACK = $(PYTHON) scripts/stack.py

# Toàn hệ thống (tên mục tiêu theo docs/SERVICES.md). Logic nằm trong scripts/, Makefile chỉ là lớp mỏng.
.PHONY: up test verify stop status clean config check
up:
	$(STACK) up
test:
	$(PYTHON) tests/acceptance/run.py
verify:
	$(PYTHON) scripts/verify.py
stop:
	$(STACK) stop
status:
	$(STACK) status
clean:
	$(STACK) clean
config:
	$(STACK) config
check:
	$(PYTHON) scripts/check_compose.py

# Phần 3 · Mô hình
.PHONY: models models-light models-init models-up models-up-light models-keys models-verify models-runtime-verify models-test models-status models-stop
models:
	$(PYTHON) scripts/models.py download
models-light:
	$(PYTHON) scripts/models.py download-light-curl
models-init:
	$(PYTHON) scripts/models.py init
models-up:
	$(PYTHON) scripts/models.py up
models-up-light:
	$(PYTHON) scripts/models.py up-light
models-keys:
	$(PYTHON) scripts/models.py keys
models-verify:
	$(PYTHON) scripts/models.py verify
models-runtime-verify:
	$(PYTHON) scripts/verify_models_runtime.py
models-test:
	$(PYTHON) -m unittest discover -s tests -p "test_models*.py" -v
models-status:
	$(PYTHON) scripts/models.py status
models-stop:
	$(PYTHON) scripts/models.py stop
