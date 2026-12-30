# The PrairieLearn image for every question in the course. It contains no tests, because
# PrairieLearn adds each question's own.
# Build the crossgrade-prairielearn base image first. See the README at the repo root.
FROM crossgrade-prairielearn
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*
