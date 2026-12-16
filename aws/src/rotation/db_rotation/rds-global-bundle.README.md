# RDS CA bundle

`rds-global-bundle.pem` is the official Amazon RDS global certificate bundle, packaged with the
rotation function so it can verify the database server certificate (`DB_SSL_CA_FILE`).

- Source: https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem
- SHA-256: 90a6f1a7978a1b1b096dca6c57511ca48d3b8cf052f8e704baf358f34ea2f21b
- Downloaded: 2026-12-15 (114 certificates)

To refresh: download the file again, update the SHA-256 above and redeploy.
