FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# Run as a non-root user (numeric, so Kubernetes can verify runAsNonRoot).
RUN useradd --system --uid 10001 --no-create-home app
USER 10001
# A job, not a server: it starts, sends what is due, and exits.
CMD ["python", "reminder.py"]
