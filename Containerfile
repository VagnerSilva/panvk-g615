# syntax=docker/dockerfile:1

FROM docker.io/library/ubuntu:24.04

ARG RUST_VERSION=1.85.1
ARG BINDGEN_VERSION=0.71.1
ARG MESON_VERSION=1.9.1
ARG SPIRV_TOOLS_COMMIT=4d2f0b40bfe290dea6c6904dafdf7fd8328ba346
ARG SPIRV_HEADERS_COMMIT=3f17b2af6784bfa2c5aa5dbb8e0e74a607dd8b3b
ARG NDK_VERSION=31.0.16996043
ARG PIP_CERT=/etc/ssl/certs/ca-certificates.crt

ENV DEBIAN_FRONTEND=noninteractive \
    PANVK_BUILDER_ROOT=/opt/panvk-builder \
    PANVK_JOBS=2 \
    ANDROID_API=35 \
    ANDROID_NDK_ROOT=/opt/panvk-builder/ndk/${NDK_VERSION} \
    LIBCLANG_PATH=/usr/lib/llvm-18/lib \
    PKG_CONFIG_PATH=/opt/panvk-builder/ci-host-deps/lib/pkgconfig \
    PIP_CERT=${PIP_CERT} \
    SSL_CERT_FILE=${PIP_CERT} \
    REQUESTS_CA_BUNDLE=${PIP_CERT} \
    CURL_CA_BUNDLE=${PIP_CERT} \
    NODE_EXTRA_CA_CERTS=/usr/local/share/ca-certificates/zscaler.crt \
    PATH=/opt/panvk-python/bin:/root/.cargo/bin:/usr/lib/llvm-18/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates openssl \
    && rm -rf /var/lib/apt/lists/*

RUN --mount=type=secret,id=zscaler_cert,required=true \
    test -s /run/secrets/zscaler_cert \
    && if grep -q 'PRIVATE KEY' /run/secrets/zscaler_cert; then \
         echo 'ERROR: supply only the public CA certificate, never a private key' >&2; exit 1; \
       fi \
    && openssl x509 -in /run/secrets/zscaler_cert -noout -checkend 0 \
    && mkdir -p /usr/local/share/ca-certificates \
    && install -m 0644 /run/secrets/zscaler_cert /usr/local/share/ca-certificates/zscaler.crt \
    && update-ca-certificates \
    && if [ "$(dpkg --print-architecture)" = amd64 ]; then \
         sed -i '/^Types:/a Architectures: amd64' /etc/apt/sources.list.d/ubuntu.sources \
         && dpkg --add-architecture arm64 \
         && rm -f /etc/apt/sources.list.d/panvk-arm64.sources \
         && printf '%s\n' \
       'deb [arch=arm64 signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] http://ports.ubuntu.com/ubuntu-ports noble main universe' \
       'deb [arch=arm64 signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] http://ports.ubuntu.com/ubuntu-ports noble-updates main universe' \
       'deb [arch=arm64 signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] http://ports.ubuntu.com/ubuntu-ports noble-security main universe' \
       'deb [arch=arm64 signed-by=/usr/share/keyrings/ubuntu-archive-keyring.gpg] http://ports.ubuntu.com/ubuntu-ports noble-backports main universe' \
            >/etc/apt/sources.list.d/panvk-arm64.list; \
       fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
       curl git unzip file zip bash jq sudo \
       build-essential cmake ninja-build pkg-config python3 python3-venv python3-pip \
       bison flex autoconf automake libtool \
       llvm-18-dev clang-18 libclang-18-dev libclang-cpp18-dev libllvmspirvlib-18-dev \
       gcc-aarch64-linux-gnu g++-aarch64-linux-gnu \
       libvulkan-dev libdrm-dev libelf-dev libexpat1-dev zlib1g-dev \
       libwayland-dev:arm64 wayland-protocols \
       libxcb1-dev:arm64 libxcb-randr0-dev:arm64 libxcb-dri3-dev:arm64 \
       libxcb-present-dev:arm64 libxcb-shm0-dev:arm64 libxcb-sync-dev:arm64 \
       libxcb-xfixes0-dev:arm64 libx11-xcb-dev:arm64 libxshmfence-dev:arm64 \
       libdrm-dev:arm64 libelf-dev:arm64 libexpat1-dev:arm64 zlib1g-dev:arm64 \
       libxrandr-dev:arm64 \
    && update-ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN python3 -m venv /opt/panvk-python \
    && /opt/panvk-python/bin/pip install \
       --cert "$PIP_CERT" \
       "meson==${MESON_VERSION}" 'Mako==1.3.10' 'PyYAML==6.0.3' 'packaging==25.0'

RUN curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs -o /tmp/rustup-init.sh \
    && sh /tmp/rustup-init.sh -y --default-toolchain "${RUST_VERSION}" --profile minimal \
    && rm -f /tmp/rustup-init.sh \
    && /root/.cargo/bin/rustup toolchain install "${RUST_VERSION}" --profile minimal \
    && /root/.cargo/bin/rustup default "${RUST_VERSION}" \
    && /root/.cargo/bin/rustup target add aarch64-linux-android aarch64-unknown-linux-gnu \
    && /root/.cargo/bin/cargo install bindgen-cli --version "${BINDGEN_VERSION}" --locked

RUN mkdir -p /opt/panvk-builder \
    && git init /opt/panvk-builder/ci-spirv-tools \
    && git -C /opt/panvk-builder/ci-spirv-tools remote add origin https://github.com/KhronosGroup/SPIRV-Tools.git \
    && git -C /opt/panvk-builder/ci-spirv-tools fetch --depth 1 origin "${SPIRV_TOOLS_COMMIT}" \
    && git -C /opt/panvk-builder/ci-spirv-tools checkout --detach FETCH_HEAD \
    && git init /opt/panvk-builder/ci-spirv-tools/external/spirv-headers \
    && git -C /opt/panvk-builder/ci-spirv-tools/external/spirv-headers remote add origin https://github.com/KhronosGroup/SPIRV-Headers.git \
    && git -C /opt/panvk-builder/ci-spirv-tools/external/spirv-headers fetch --depth 1 origin "${SPIRV_HEADERS_COMMIT}" \
    && git -C /opt/panvk-builder/ci-spirv-tools/external/spirv-headers checkout --detach FETCH_HEAD \
    && cmake -S /opt/panvk-builder/ci-spirv-tools \
       -B /opt/panvk-builder/build-ci-spirv-tools -G Ninja \
       -DCMAKE_BUILD_TYPE=Release \
       -DCMAKE_INSTALL_PREFIX=/opt/panvk-builder/ci-host-deps \
       -DCMAKE_INSTALL_LIBDIR=lib \
       -DSPIRV_SKIP_TESTS=ON -DSPIRV_SKIP_EXECUTABLES=ON \
    && cmake --build /opt/panvk-builder/build-ci-spirv-tools --parallel 2 \
    && cmake --install /opt/panvk-builder/build-ci-spirv-tools

COPY scripts/fetch-ndk.sh /tmp/fetch-ndk.sh
RUN chmod 0755 /tmp/fetch-ndk.sh \
    && /tmp/fetch-ndk.sh --work /opt/panvk-builder \
    && rm -f /tmp/fetch-ndk.sh

WORKDIR /workspace

CMD ["sleep", "infinity"]
