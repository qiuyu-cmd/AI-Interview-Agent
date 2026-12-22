FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2
COPY requirements.txt /opt/pdf/requirements.txt
RUN pip install --disable-pip-version-check --no-cache-dir --no-deps \
    --require-hashes -r /opt/pdf/requirements.txt \
    && python -c "import pypdf, pyseccomp"
COPY --chmod=0444 parse.py /opt/pdf/parse.py
