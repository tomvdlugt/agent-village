FROM python:3.13-alpine
ENV PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY server.py seed.json ./
COPY public ./public
VOLUME /data
EXPOSE 8095
HEALTHCHECK --interval=1m --timeout=5s CMD wget -qO- http://127.0.0.1:8095/health || exit 1
CMD ["python", "-u", "/app/server.py"]
