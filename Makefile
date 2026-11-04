.PHONY: help install up down seed download-olist generate-synthetic test lint fmt dq mdm mlflow-ui clean

help:
	@echo "Enterprise Customer Intelligence Platform — dev commands"
	@echo "  make install           Install Python dependencies (pip, editable)"
	@echo "  make up                Start local stack (MinIO, Postgres, MLflow) via docker-compose"
	@echo "  make down              Stop local stack"
	@echo "  make seed              Download Olist + generate all synthetic data (one command, see DATA_MODEL.md)"
	@echo "  make download-olist    Download only the Olist dataset from Kaggle"
	@echo "  make generate-synthetic  Generate only the synthetic CRM/marketing/support/web/finance/docs data"
	@echo "  make dq                Run the Great Expectations data quality suite"
	@echo "  make mdm               Run the entity resolution / golden record pipeline"
	@echo "  make test              Run unit + data tests"
	@echo "  make lint              Run ruff + mypy"
	@echo "  make mlflow-ui         Launch the local MLflow tracking UI"
	@echo "  make clean             Remove generated data and caches"

install:
	pip install -e ".[dev,pyspark,docs-pdf]"

up:
	docker compose up -d
	@echo "MinIO console: http://localhost:9001 (minioadmin/minioadmin)"
	@echo "MLflow UI:     http://localhost:5000"

down:
	docker compose down

download-olist:
	python ingestion/olist/download.py

generate-synthetic:
	python data/synthetic/generate_all.py --profile local

seed: download-olist generate-synthetic
	@echo "All datasets ready under data/raw/ and data/synthetic/ — see DATA_MODEL.md"

dq:
	python data_quality/run_checkpoint.py --suite customer_suite

mdm:
	python mdm/entity_resolution/run.py

test:
	pytest -q

# --- camada enterprise v2 -------------------------------------------------

up-enterprise:            ## sobe brokers/DB locais (Redpanda/Kafka, RabbitMQ, Postgres)
	docker compose -f docker-compose.enterprise.yml up -d

down-enterprise:
	docker compose -f docker-compose.enterprise.yml down -v

test-enterprise:          ## roda toda a suíte da camada v2 (sem brokers: integração é skipada)
	pytest -q services/inference-service/tests platform/messaging/tests platform/read_models/tests ml-platform/adversarial-evaluation/tests data-platform/data-products
	python data-platform/data-products/validate.py
	behave tests/bdd

test-integration:         ## roda os testes que exigem brokers reais (após `make up-enterprise`)
	RUN_INTEGRATION=1 pytest -q -m integration services/inference-service/tests platform/messaging/tests

proto:                    ## regenera os stubs gRPC do inference-service
	cd services/inference-service && python -m grpc_tools.protoc -I proto \
		--python_out=src/inference_service/interfaces/grpc_gen \
		--grpc_python_out=src/inference_service/interfaces/grpc_gen proto/inference.proto

lint:
	ruff check .
	mypy --ignore-missing-imports . || true

mlflow-ui:
	mlflow ui --backend-store-uri ./mlflow/mlruns --port 5000

clean:
	rm -rf data/raw/olist data/synthetic/*/*.csv data/documents/*.md data/documents/*.pdf .pytest_cache **/__pycache__

# --- migration/teradata (Teradata -> Databricks) ---------------------------------------------
.PHONY: migration-test migration-demo migration-plan migration-spark-image migration-spark-test

migration-test:           ## suíte offline (sem JVM): contrato, CDC, reconciliação, SQL
	python -m pytest tests/migration -q

migration-demo:           ## unload sintético + DAG completo (engine sqlite)
	python -m migration.teradata demo --output .migration/demo

migration-plan:           ## assessment dos scripts legados de exemplo + ondas/estimativa
	python -m migration.teradata plan

migration-spark-image:    ## constrói a imagem Spark 3.5 + Delta 3.2 (JVM 17)
	docker build -f migration/docker/Dockerfile.spark-delta -t argus-spark-delta:3.5 migration/docker

migration-spark-test:     ## suíte completa com Spark/Delta reais dentro da imagem
	docker run --rm -v "$(CURDIR):/work" -e RUN_DELTA_TESTS=1 argus-spark-delta:3.5 \
	  python -m pytest tests/migration -q -rs

# --- governance control plane (catálogo, RBAC, incidentes, lineage, FinOps, IA) -----------------
.PHONY: governance-test governance-demo governance-kpis governance-terraform-diff

governance-test:          ## suíte do control plane (offline, determinística)
	python -m pytest tests/governance -q

governance-demo:          ## cenário financeiro sintético + relatório + estado p/ o dashboard
	python -m governance.control_plane demo --db-file data/governance/control_plane.db

governance-kpis:          ## KPIs de governança (N/A quando não há dados)
	python -m governance.control_plane kpis --month 2026-10

governance-terraform-diff: ## privilégios pretendidos x declarados no Terraform (exit 2 se divergir)
	python -m governance.control_plane terraform-diff
