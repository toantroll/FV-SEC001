FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY campaign_analyzer.py .
VOLUME ["/data", "/output"]
ENTRYPOINT ["python", "campaign_analyzer.py", "--output-dir", "/output"]
CMD ["--input", "/data/data.csv"]
