.PHONY: install test run serve docker deploy
install:
	pip install -e ".[dev]"
test:
	pytest -q
run:
	python -m talktrack.cli run
serve:
	python -m talktrack.cli serve --port 8080
docker:
	docker build -t talktrack .
deploy:
	./deploy/cloudrun.sh
