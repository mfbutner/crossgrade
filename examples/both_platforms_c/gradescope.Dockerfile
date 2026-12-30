# The Gradescope image for one assignment. It contains the tests.
# Build crossgrade-gradescope and crossgrade-c-tools first. See the README at the repo root.
FROM crossgrade-gradescope
COPY --from=crossgrade-c-tools / /
RUN install-c-tools
COPY questions/total/tests/platforms /crossgrade/course/platforms
