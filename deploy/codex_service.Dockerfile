FROM dfy-codex:0.178.0 AS cli
FROM python:3.12-slim@sha256:12316debbfb86890f6b2d825820612741ba527ad5a44e3902759141d572bfe8f
COPY --from=cli /bin/codex /bin/codex-code-mode-host /bin/
COPY --chmod=0444 codex_gate.py codex_worker.py /
RUN mkdir /ipc && chown 10009:10001 /ipc && chmod 750 /ipc
USER 10009:10001
ENTRYPOINT ["python","-IB"]
