FROM python:3.12-slim
WORKDIR /proyecto
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY . .
# Usuario sin privilegios. Es dueño de la carpeta porque la base de ejemplo se crea al arrancar.
RUN useradd --create-home app && chown app /proyecto
USER app
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
