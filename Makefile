.PHONY: run test up

run:
	docker build -t voiceguard-demo .
	docker run --rm voiceguard-demo

test:
	pytest -q

up:
	docker compose up -d --build
