#!/usr/bin/env bash
# Gradescope autograder setup script.
#
# Intentionally a no-op. This probe autograder does not grade anything: it just
# copies a static results.json into place. That needs nothing beyond coreutils,
# which every Gradescope Ubuntu base image already has. No apt-get, no pip.
#
# The spec requires setup.sh to exist at the root of the zip, so it exists.
exit 0
