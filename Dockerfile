FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src/ src/
RUN python -m pip install --no-cache-dir . \
    && useradd --create-home --uid 10001 evaluator
USER evaluator
ENTRYPOINT ["agent-eval"]
CMD ["run", "--out", "/tmp/eval", "--require-guarded-pass"]
