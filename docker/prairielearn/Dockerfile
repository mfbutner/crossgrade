# The base image for a course's PrairieLearn grader. Build it from the repo root:
#   docker build --platform linux/amd64 -t crossgrade-prairielearn -f docker/prairielearn/Dockerfile .
# It holds no tests. PrairieLearn mounts a question's own at /grade/tests.
FROM ubuntu:24.04

LABEL org.opencontainers.image.source="https://github.com/mfbutner/crossgrade"

RUN apt-get update && apt-get -y upgrade && rm -rf /var/lib/apt/lists/*

# The uv version also fixes the Python patch version.
COPY --from=ghcr.io/astral-sh/uv:0.12.21 /uv /usr/local/bin/uv
ENV UV_PYTHON_INSTALL_DIR=/opt/python
RUN uv venv --python 3.14 --managed-python /opt/crossgrade

# Student programs run as this user. The ID is one a file mounted from the host is
# unlikely to have.
RUN useradd --uid 61847 --user-group --create-home --shell /usr/sbin/nologin student \
    && mkdir /student

COPY pyproject.toml README.md LICENSE /tmp/crossgrade/
COPY crossgrade /tmp/crossgrade/crossgrade
RUN uv pip install --no-cache --python /opt/crossgrade/bin/python /tmp/crossgrade \
    && rm -rf /tmp/crossgrade

COPY --chmod=755 docker/prairielearn/run_autograder /crossgrade/run_autograder

# Hide Crossgrade from student programs. It also hides /grade when it starts. The virtual
# environment stays readable, so that student programs can use the packages a course installs.
RUN chmod 700 /crossgrade \
        "$(/opt/crossgrade/bin/python -c 'import crossgrade; print(*crossgrade.__path__)')"

ENTRYPOINT ["/crossgrade/run_autograder"]
