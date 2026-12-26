# The base image for a course's Gradescope autograder. Build it from the repo root:
#   docker build --platform linux/amd64 -t crossgrade-gradescope -f docker/gradescope/Dockerfile .
FROM gradescope/autograder-base:ubuntu-22.04

LABEL org.opencontainers.image.source="https://github.com/mfbutner/crossgrade"

# The base image was last updated in 2023. Keep Gradescope's own config files.
RUN apt-get update \
    && apt-get -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold upgrade \
    && rm -rf /var/lib/apt/lists/*

# Python 3.14 goes in /opt/crossgrade. Gradescope's own scripts run with `python3`
# and need it to stay 3.10. The uv version also fixes the Python patch version.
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
    && rm -rf /tmp/crossgrade \
    && mkdir -p /crossgrade/course

COPY --chmod=755 docker/gradescope/run_autograder /autograder/run_autograder

# Hide the tests, the results and Crossgrade from student programs. Crossgrade does this
# again when it starts. Lock /crossgrade and not /crossgrade/course, because a course
# mounted read-only can't be changed. The virtual environment stays readable, so that
# student programs can use the packages a course installs.
RUN chmod 700 /autograder /crossgrade \
        "$(/opt/crossgrade/bin/python -c 'import crossgrade; print(*crossgrade.__path__)')"
