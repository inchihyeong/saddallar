FROM flyway/flyway:11.15.0@sha256:e2c4b8359280e920c8f6cbf8be6d41527eb04f8fa631da78abbe0e96a18e35a9

ENV FLYWAY_LOCATIONS=filesystem:/flyway/sql \
    FLYWAY_VALIDATE_MIGRATION_NAMING=true

COPY migrations/ /flyway/sql/
