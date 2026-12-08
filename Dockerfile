# Simulator image: API + live stream + built web UI on port 8099.
#   docker build -t velocity-bus-simulator .
#   docker run -p 8099:8099 -v velocity-sim-data:/app/data velocity-bus-simulator

FROM node:22-alpine AS ui
WORKDIR /app/ui
COPY ui/package.json ui/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY ui/ ./
RUN npm run build

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    VSIM__SERVER__HOST=0.0.0.0
WORKDIR /app
COPY backend/ backend/
RUN pip install --no-cache-dir -e "backend[postgres]"
COPY config/ config/
COPY contracts/ contracts/
COPY --from=ui /app/ui/dist ui/dist
RUN mkdir -p data
VOLUME ["/app/data"]
EXPOSE 8099
CMD ["velocity-sim", "--config", "config/simulator.config.yaml", "serve"]
