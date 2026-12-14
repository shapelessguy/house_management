# ChatMock from PyPI, pinned: the same package as a host install, rather
# than a third-party image. Bump the version here to update it. serve.py
# puts it behind the users.db tokens of CHATMOCK_USERS.
FROM python:3.12-slim
RUN pip install --no-cache-dir chatmock==1.41
COPY serve.py /app/serve.py
ENV CHATGPT_LOCAL_HOME=/data
EXPOSE 8000
CMD ["python", "/app/serve.py"]
