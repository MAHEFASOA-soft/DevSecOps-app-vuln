FROM python:3.9

RUN apt-get update
RUN apt-get install -y curl vim

ENV PYTHONUNBUFFERED=1
RUN mkdir -p /app && cd /app
WORKDIR /app

ADD requirements.txt .
RUN pip install --upgrade pip
RUN pip install -r requirements.txt

COPY . .

EXPOSE 5000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/health', timeout=2)"
CMD gunicorn --workers 2 --threads 4 --preload --bind 0.0.0.0:5000 app:app
