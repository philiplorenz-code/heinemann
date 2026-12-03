FROM python:3.13.13-slim
WORKDIR /app
COPY services/*.py scripts/validate_employee.py ./
ENTRYPOINT ["python", "-u", "server.py"]
