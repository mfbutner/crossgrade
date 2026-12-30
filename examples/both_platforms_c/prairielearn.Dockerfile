# The PrairieLearn image for every C and C++ question in the course. It contains no tests,
# because PrairieLearn adds each question's own.
# Build crossgrade-prairielearn and crossgrade-c-tools first. See the README at the repo root.
FROM crossgrade-prairielearn
COPY --from=crossgrade-c-tools / /
RUN install-c-tools
