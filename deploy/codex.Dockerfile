# 仅接受官方 npm 的 Linux x64 包，构建前下载到独立空目录。
FROM python:3.12-slim@sha256:12316debbfb86890f6b2d825820612741ba527ad5a44e3902759141d572bfe8f AS unpack
COPY cli.tgz /
RUN python -c "import hashlib,base64; assert hashlib.file_digest(open('/cli.tgz','rb'),'sha512').digest()==base64.b64decode('B/+rnXGqC65TJO29PE38R2W/q+fdUe3l/+EMtStML5l2+0RHWO++8U2nOYMz26CYIeXO4b/m6eQluGbi9Upb+g==')" && \
    tar xzf /cli.tgz --strip-components=3 package/vendor/x86_64-unknown-linux-musl/bin/codex \
        package/vendor/x86_64-unknown-linux-musl/bin/codex-code-mode-host && \
    test "$(codex --version)" = "codex-cli 0.178.0"

FROM scratch
COPY --from=unpack /bin/codex /bin/codex-code-mode-host /bin/
COPY --from=unpack /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/
USER 10009:10009
ENV HOME=/job CODEX_HOME=/job
WORKDIR /tmp
ENTRYPOINT ["/bin/codex","exec","--strict-config","--ephemeral","--ignore-user-config","--ignore-rules","--skip-git-repo-check","--sandbox","read-only","-c","approval_policy='never'","-c","web_search='disabled'","--disable","shell_tool","--disable","unified_exec","--disable","plugins","--disable","multi_agent","--disable","view_image","--json"]
CMD ["--disable","image_generation","-"]
