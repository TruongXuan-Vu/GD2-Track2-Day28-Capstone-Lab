PYTHON ?= python

.PHONY: models models-light models-init models-up models-up-light models-keys models-verify models-test models-status models-stop
models:
	$(PYTHON) scripts/models.py download
models-light:
	$(PYTHON) scripts/models.py download-light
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
models-test:
	$(PYTHON) -m unittest discover -s tests -p "test_models*.py" -v
models-status:
	$(PYTHON) scripts/models.py status
models-stop:
	$(PYTHON) scripts/models.py stop
