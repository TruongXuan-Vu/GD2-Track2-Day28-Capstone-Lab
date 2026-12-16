FROM python:3.12.10-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN pip install --no-cache-dir "litellm[proxy]==1.111.0" "prometheus-client>=0.20,<1" "langfuse>=4.7,<5"
RUN pip install --no-cache-dir "prisma==0.11.0"
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 openssl && rm -rf /var/lib/apt/lists/*
RUN python -c "import pathlib, subprocess; schema=pathlib.Path('/usr/local/lib/python3.12/site-packages/litellm/proxy/schema.prisma'); subprocess.run(['prisma','generate','--schema',str(schema)],check=True); __import__('prisma.builder')"
WORKDIR /app
ENTRYPOINT ["litellm"]
