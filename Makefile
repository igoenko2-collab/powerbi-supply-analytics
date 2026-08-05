.PHONY: install data warehouse charts kpi test all clean

install:
	pip install -r requirements.txt

data:
	python scripts/generate_dataset.py

warehouse: data
	python scripts/build_warehouse.py

charts: warehouse
	python analysis/make_charts.py

kpi:
	python scripts/build_warehouse.py --run-kpi

test:
	python -m unittest discover -s tests -v

all: charts test

clean:
	rm -f warehouse.db docs/img/*.png
	find . -name __pycache__ -type d -exec rm -rf {} +
