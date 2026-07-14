FROM python:3.12-slim

WORKDIR /opt/porthole

COPY app/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/

# non-root
RUN useradd --uid 10001 --no-create-home porthole
USER 10001

EXPOSE 8080
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
