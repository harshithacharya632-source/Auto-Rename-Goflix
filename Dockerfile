FROM python:3.10-slim

WORKDIR /app
COPY . /app/

# install system deps (gcc for TgCrypto, ffmpeg for rename/convert, mkvtoolnix for instant MKV metadata)
RUN apt-get update && apt-get install -y \
    gcc \
    libffi-dev \
    ffmpeg \
    mkvtoolnix \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --upgrade pip
RUN pip install -r requirements.txt

CMD ["python", "bot.py"]
