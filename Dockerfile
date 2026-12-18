FROM python:3.13-slim
WORKDIR /app
COPY server.py /app/server.py
COPY static /app/static
RUN mkdir -p /var/data
ENV PORT=10000
ENV DATABASE_PATH=/var/data/nikolai.sqlite3
EXPOSE 10000
CMD ["python", "-u", "server.py"]
