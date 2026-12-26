# ghcr-pull-probe

A Gradescope image that grades nothing. It answers two questions:

1. Can Gradescope pull a public image from GitHub's container registry (`ghcr.io`)? Its docs only name Docker Hub.
2. Can an instructor see stdout when `stdout_visibility` is `hidden`? This is `SPEC.md` §6 item 7.

Every submission gets 7 out of 10, whatever is submitted.

## Push

Run these from this directory. The first command opens a browser to give `gh` permission to push packages.

```bash
gh auth refresh -h github.com -s write:packages
gh auth token | docker login ghcr.io -u mfbutner --password-stdin

docker build --platform linux/amd64 --provenance=false -t ghcr.io/mfbutner/crossgrade-ghcr-probe:v1 .
docker push ghcr.io/mfbutner/crossgrade-ghcr-probe:v1
```

`--provenance=false` pushes a plain single-image manifest, so an unusual manifest can't be the reason a pull fails.

## Make it public

New packages are private. Open <https://github.com/users/mfbutner/packages/container/crossgrade-ghcr-probe/settings>, choose **Change visibility**, then **Public**. GitHub doesn't let you make a public package private again, but you can delete it.

Check that it can be pulled without logging in:

```bash
DOCKER_CONFIG=$(mktemp -d) docker pull ghcr.io/mfbutner/crossgrade-ghcr-probe:v1
```

## Try it on Gradescope

1. Create a throwaway programming assignment worth 10 points.
2. On the autograder page, choose the manual Docker configuration and enter `ghcr.io/mfbutner/crossgrade-ghcr-probe:v1`.
3. Submit any file, once as an instructor and once as a test student.

## Results

Run on 2026-12-25, viewed as an instructor.

| Question | Expected | Observed |
|---|---|---|
| Does Gradescope accept the image name? | Yes | Yes, and it ran |
| Does a submission score 7 out of 10? | Yes | Yes, on the test entry |
| Does the instructor see `PROBE_HIDDEN_STDOUT`? | Yes | Yes, under "Autograder Output (hidden from students)" |
| Does the student see `PROBE_HIDDEN_STDOUT`? | No | Not checked as a student. Gradescope's label says it is hidden. |

If the image is rejected or can't be pulled, push the same image to Docker Hub and try again. If that works, the registry was the problem.
