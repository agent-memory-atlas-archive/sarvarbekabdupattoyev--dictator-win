# dictator-relay: per-boot token holder between the agent container and the Windows host proxy.
#   docker build -t dictator-relay docker/relay
FROM python:3.12-slim
COPY relay.py /relay.py
RUN sed -i 's/\r$//' /relay.py
LABEL dictator.relay="1"
ENTRYPOINT ["python3", "-u", "/relay.py"]
