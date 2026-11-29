FROM python:3.12-slim
WORKDIR /worker
RUN pip install --no-cache-dir httpx==0.28.1
COPY sidecar.py .
COPY paimon_gateway paimon_gateway
USER 10000:10000
ENTRYPOINT ["python","-B","-u","sidecar.py"]
