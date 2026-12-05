IMAGE ?= yubi-mm:latest
OUT   ?= $(CURDIR)/out
# run the container as the invoking user so reports written to the bind mount are owned by you
DOCKER_USER := $(shell id -u 2>/dev/null || echo 10001):$(shell id -g 2>/dev/null || echo 10001)

.PHONY: run build test bench docker-shell local-install local-run local-test clean

## One command: build the image and run the in-sample + out-of-sample evaluation (< 3 min).
run: build
	mkdir -p "$(OUT)"
	docker run --rm --user $(DOCKER_USER) -v "$(OUT):/app/out" $(IMAGE)

build:
	docker build -t $(IMAGE) .

## Full automated test suite (unit, property-based invariants, adversarial, regression, benchmarks).
test: build
	docker run --rm --entrypoint python $(IMAGE) -m pytest -p no:cacheprovider

## Full benchmark behind docs/results: 6 seeds x 300 s per suite + extreme stress suite
## (~3-5 min depending on cores).
bench: build
	mkdir -p "$(OUT)"
	docker run --rm --user $(DOCKER_USER) -v "$(OUT):/app/out" $(IMAGE) \
		run --config configs/default.yaml configs/oos.yaml configs/stress.yaml --out out

docker-shell: build
	docker run --rm -it --entrypoint bash $(IMAGE)

## Without Docker (Python 3.11 required)
local-install:
	python -m pip install --require-hashes --no-deps -r requirements.lock

local-run:
	PYTHONPATH=src python -m mm run --config configs/default.yaml configs/oos.yaml --seeds 3 --horizon 240 --out out

local-test:
	python -m pytest -p no:cacheprovider

clean:
	rm -rf out .pytest_cache .hypothesis
