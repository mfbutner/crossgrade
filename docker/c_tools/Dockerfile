# C and C++ tools for both platforms' images. Build it from the repo root. The first time takes
# 15 to 25 minutes, because it compiles gcc:
#   docker build --platform linux/amd64 -t crossgrade-c-tools docker/c_tools
# Then in an image for either platform:
#   COPY --from=crossgrade-c-tools / /
#   RUN install-c-tools

# Gradescope's Ubuntu. What is compiled here also runs on PrairieLearn's newer one, but not the
# other way around.
FROM ubuntu:22.04 AS build
RUN apt-get update \
    && apt-get install -y --no-install-recommends bzip2 ca-certificates g++ m4 make wget xz-utils
ADD --checksum=sha256:154ab23b60070e8f27013c22977f1129425d67d1e8acd6e13010e617811e4cff \
    https://ftp.gnu.org/gnu/binutils/binutils-2.47.tar.xz /tmp/binutils.tar.xz
ADD --checksum=sha256:e6738e29597f733270731aa90600f37ffdc045079dfc27ec7e8192cc81085c3e \
    https://ftp.gnu.org/gnu/gcc/gcc-16.2.0/gcc-16.2.0.tar.xz /tmp/gcc.tar.xz
ADD --checksum=sha256:dd16fb1d67bfab79a72f5e8390735c49e3e8e70b4945a15ab1f81ddb78658fb3 \
    https://ftp.gnu.org/gnu/make/make-4.4.1.tar.gz /tmp/make.tar.gz
ADD --checksum=sha256:0a00a79ae6bf9f829d9b88a9b1a770db7a5d6fc188cc18cdec698916ec9c257a \
    https://github.com/Kitware/CMake/releases/download/v4.5.2/cmake-4.5.2-linux-x86_64.tar.gz \
    /tmp/cmake.tar.gz

# First, because this gcc's output needs a newer assembler than Ubuntu's.
RUN mkdir /tmp/binutils && cd /tmp/binutils \
    && tar -xJf /tmp/binutils.tar.xz --strip-components=1 \
    && ./configure --quiet --prefix=/usr/local --build=x86_64-linux-gnu --enable-plugins \
        --disable-nls --disable-gprofng --disable-werror \
    && make -s -j8 MAKEINFO=true >/dev/null && make -s MAKEINFO=true install-strip >/dev/null \
    && rm -r /tmp/binutils
RUN mkdir -p /tmp/gcc/build && cd /tmp/gcc \
    && tar -xJf /tmp/gcc.tar.xz --strip-components=1 \
    && contrib/download_prerequisites >/dev/null \
    && cd build \
    && ../configure --quiet --prefix=/usr/local --build=x86_64-linux-gnu \
        --enable-languages=c,c++ --disable-multilib --disable-bootstrap --disable-nls \
    && make -s -j8 MAKEINFO=true >/tmp/gcc.log 2>&1 || { tail -n 50 /tmp/gcc.log; exit 1; } \
    && make -s MAKEINFO=true install-strip >/dev/null 2>&1 \
    && rm -r /tmp/gcc
RUN mkdir /tmp/make && cd /tmp/make \
    && tar -xzf /tmp/make.tar.gz --strip-components=1 \
    && ./configure --quiet --prefix=/usr/local && make -s -j8 install >/dev/null \
    && rm -r /tmp/make
RUN tar -xzf /tmp/cmake.tar.gz -C /usr/local --strip-components=1 \
        --exclude='*/doc' --exclude='*/man' --exclude='*/cmake-gui*' \
    && cd /usr/local \
    && ln -s gcc bin/cc \
    && rm -rf bin/lto-dump etc games man sbin share/info share/man src

FROM scratch
LABEL org.opencontainers.image.source="https://github.com/mfbutner/crossgrade"
COPY --from=build /usr/local /usr/local
ADD --checksum=sha256:8b2a587ffd672c4687e7581dad4b2f6c1bb2ad6b480cd9771ba2ff48e0b8c75d \
    https://apt.llvm.org/llvm-snapshot.gpg.key /usr/local/share/llvm.asc
COPY --chmod=755 install-c-tools /usr/local/bin/install-c-tools
