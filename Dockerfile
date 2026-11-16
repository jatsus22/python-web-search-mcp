FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY python_mcp /app/python_mcp
ENV MCP_HOST=0.0.0.0 PORT=8080
EXPOSE 8080
CMD ["python", "-m", "python_mcp.server"]
