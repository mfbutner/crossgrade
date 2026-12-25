# The harness runs as root and grades a working copy

The harness must be able to read whatever a student's program leaves behind. The unprivileged student user owns those files and can make them unreadable to anyone but root, by accident or to avoid a zero. We therefore run the harness as root and drop privileges only for the student's process.

Each run copies the submission to a directory outside the platform's own tree and gives that copy to the student user. Changing ownership in place would also change the instructor's files on the host when a container is tested with a bind mount.

## Considered options

- **Access control lists.** A file's owner can remove them.
- **A non-root user with extra Linux capabilities.** The platforms launch the container, so we don't control the flags this needs.

## Consequences

- Instructor test code runs as root.
- Tests must read the working copy, not the platform's directory.
- The working copy is recreated for each run, not each test, so tests can see each other's changes to it.

Full reasoning: [SPEC.md](../../SPEC.md) §8 (security and isolation), §4 "Filesystem paths a test may use".
