#!/bin/sh
# Loads the Blood Network workflow and its credentials, publishes it, then starts n8n.
# Runs on every start, so the workflow in this repository is always the one in use.
set -e
umask 077
cat > /tmp/creds.json <<JSON
[{"id":"bnheaderauth0001","name":"Blood Network key","type":"httpHeaderAuth","data":{"name":"X-BN-Key","value":"$BN_N8N_KEY"}},
 {"id":"bnsmtpmailpit001","name":"Local inbox (Mailpit)","type":"smtp","data":{"user":"","password":"","host":"mailpit","port":1025,"secure":false,"disableStartTls":true}}]
JSON
n8n import:credentials --input=/tmp/creds.json
rm /tmp/creds.json
n8n import:workflow --input=/seed/workflow.json
n8n publish:workflow --id=bloodnetwork0001
exec n8n start
