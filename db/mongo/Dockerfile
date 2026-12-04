# Petite image pour importer le catalogue Kaggle dans MongoDB au démarrage (service catalog-init)
FROM python:3.11-slim-bookworm
RUN pip install --no-cache-dir "pandas==2.*" "pymongo==4.*"
WORKDIR /app
COPY import_catalog.py .
CMD ["python", "import_catalog.py", "/data/kaggle/product_info.csv"]
