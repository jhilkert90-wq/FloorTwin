FROM python:3.11-slim

ARG BUILD_ARCH
ARG BUILD_DATE
ARG BUILD_REF
ARG BUILD_VERSION

LABEL \
    io.hass.name="FloorTwin" \
    io.hass.description="Underfloor heating control with a two-node room + screed model" \
    io.hass.arch="${BUILD_ARCH}" \
    io.hass.type="addon" \
    io.hass.version=${BUILD_VERSION} \
    org.opencontainers.image.title="FloorTwin" \
    org.opencontainers.image.source="https://github.com/jhilkert90-wq/FloorTwin" \
    org.opencontainers.image.licenses="MIT" \
    org.opencontainers.image.created=${BUILD_DATE} \
    org.opencontainers.image.revision=${BUILD_REF} \
    org.opencontainers.image.version=${BUILD_VERSION}

ENV LANG=C.UTF-8 PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y --no-install-recommends bash curl tzdata \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip3 install --no-cache-dir --upgrade pip \
    && pip3 install --no-cache-dir -r /app/requirements.txt \
    && rm -rf /root/.cache/pip

# Only the FloorTwin package.
COPY app/floortwin/ /app/floortwin/
# 0.81.0: option names and help texts for the expert settings on the dashboard
COPY floortwin/translations/ /app/floortwin/addon_translations/
RUN chmod +x /app/floortwin/run.sh

EXPOSE 3001 8099
CMD ["/app/floortwin/run.sh"]
