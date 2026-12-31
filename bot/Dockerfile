FROM python:3.12-slim

RUN useradd --create-home --uid 10002 opengiskzbot
WORKDIR /app/bot
COPY bot/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY bot/bot.py ./bot.py

USER opengiskzbot
CMD ["python3", "bot.py"]
