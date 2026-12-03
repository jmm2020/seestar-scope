# Headless Stellarium 24.4 with the Remote Control API enabled, for SeestarScope.
# Ubuntu's package omits RemoteControl and the source build links plugins statically,
# so we build the full app from source and overlay it on the distro package's
# dependency closure (same version 24.4, same Qt 6.4.2 — ABI compatible).
FROM ubuntu:24.04 AS builder

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        git cmake g++ make ca-certificates \
        qt6-base-dev qt6-base-private-dev qt6-httpserver-dev qt6-declarative-dev \
        qt6-charts-dev qt6-serialport-dev qt6-svg-dev qt6-tools-dev \
        qt6-positioning-dev qt6-multimedia-dev \
        libgl-dev zlib1g-dev libxkbcommon-dev libxkbcommon-x11-dev \
    && rm -rf /var/lib/apt/lists/*

RUN git clone --depth 1 --branch v24.4 https://github.com/Stellarium/stellarium /src
WORKDIR /src
RUN cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
        -DENABLE_NLS=OFF -DENABLE_GPS=OFF -DENABLE_MEDIA=OFF \
        -DENABLE_TESTING=OFF \
    && cmake --build build -j"$(nproc)" \
    && cmake --install build --prefix /install

FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        stellarium \
        xvfb \
        libgl1-mesa-dri \
        libglx-mesa0 \
        libqt6httpserver6 \
        libqt6serialport6 libqt6concurrent6t64 libqt6charts6 \
        libqt6openglwidgets6t64 libqt6widgets6t64 libqt6opengl6t64 \
        libqt6qml6 libqt6gui6t64 libqt6svg6 libqt6quick6 \
        ca-certificates \
        tzdata \
        curl \
    && rm -rf /var/lib/apt/lists/*

# Overlay the source build (binary + data + statically linked RemoteControl).
COPY --from=builder /install/ /usr/

# Full working config (RemoteControl enabled + autostart, site location).
# Stellarium regenerates plugin defaults from a partial seed, so force-copy
# the complete captured config on every start.
COPY config.ini /opt/stellarium-config.ini

ENV DISPLAY=:99 \
    LIBGL_ALWAYS_SOFTWARE=1 \
    TZ=America/New_York

EXPOSE 8090

CMD ["sh", "-c", "mkdir -p /root/.stellarium && cp /opt/stellarium-config.ini /root/.stellarium/config.ini; rm -f /tmp/.X99-lock /tmp/.X11-unix/X99; Xvfb :99 -screen 0 1280x720x24 -nolisten tcp & exec stellarium"]
