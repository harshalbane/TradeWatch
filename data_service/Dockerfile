FROM python:3.13-slim
WORKDIR /app
COPY data_service/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY data_service/bars.py data_service/ingest.py data_service/main.py data_service/research.py data_service/stored.py data_service/yahoo.py ./data_service/
COPY analysis/agent_positions.py analysis/news.py analysis/pattern_detector.py ./analysis/
COPY data/stocks.py ./data/
COPY time_utils.py .
ENV TRADEWATCH_BAR_DIR=/bars
EXPOSE 8000
CMD ["uvicorn", "data_service.main:app", "--host", "0.0.0.0", "--port", "8000"]
