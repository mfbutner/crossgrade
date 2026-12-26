# Probe: can Gradescope pull an image from GitHub's container registry?
# It grades nothing. See README.md.
FROM gradescope/autograder-base:ubuntu-22.04

LABEL org.opencontainers.image.source="https://github.com/mfbutner/crossgrade"
LABEL org.opencontainers.image.description="Probe image for Gradescope registry support. Not a grader."

COPY --chmod=755 run_autograder /autograder/run_autograder
COPY results.json /probe/results.json
