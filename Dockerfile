ARG BASE=ubuntu:24.04
FROM ${BASE}
RUN if command -v apt-get >/dev/null; then \
      apt-get update && apt-get install -y openssh-server openssh-client curl ca-certificates procps nano && rm -rf /var/lib/apt/lists/*; \
    else \
      dnf install -y openssh-server openssh-clients procps-ng nano tar gzip && dnf clean all; \
    fi
RUN curl -sSf https://sshx.io/get | sh
CMD ["sleep", "infinity"]
