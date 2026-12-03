FROM python:3.13-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY papertool /app/papertool
USER 10001:10001
CMD ["python", "-m", "papertool"]
