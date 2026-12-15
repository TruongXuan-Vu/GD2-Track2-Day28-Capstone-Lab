PYTHON ?= python

.PHONY: models models-init models-up models-keys models-verify models-test models-status models-stop
models:
	$(PYTHON) scripts/models.py download
models-init:
	$(PYTHON) scripts/models.py init
models-up:
	$(PYTHON) scripts/models.py up
models-keys:
	$(PYTHON) scripts/models.py keys
models-verify:
	$(PYTHON) scripts/models.py verify
models-test:
	$(PYTHON) -m unittest discover -s tests -p "test_models*.py" -v
models-status:
	$(PYTHON) scripts/models.py status
models-stop:
	$(PYTHON) scripts/models.py stop
