FROM postgres:16-bookworm

RUN install -d -m 0700 -o postgres -g postgres /pitr /pitr/base /pitr/wal
COPY dfms-archive-wal dfms-pitr-basebackup dfms-pitr-restore /usr/local/bin/
RUN sed -i 's/\r$//' /usr/local/bin/dfms-* && chmod 0755 /usr/local/bin/dfms-*
