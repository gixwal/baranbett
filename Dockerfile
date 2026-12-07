FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Keep the application outside /app so a platform bind mount cannot hide it.
WORKDIR /usr/src/telegram-casino

COPY requirements.txt ./requirements.txt
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir -r requirements.txt \
    && python -c "import aiogram; from aiogram import Bot, Dispatcher; print('aiogram', aiogram.__version__, 'ready')"

COPY main.py ./main.py

CMD ["python", "-u", "main.py"]
