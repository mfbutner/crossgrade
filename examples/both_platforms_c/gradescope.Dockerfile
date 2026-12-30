# The Gradescope image for one assignment. It contains the tests.
# Build the crossgrade-gradescope base image first. See the README at the repo root.
FROM crossgrade-gradescope
COPY questions/total/tests/platforms /crossgrade/course/platforms
