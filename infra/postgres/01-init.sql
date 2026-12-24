-- Runs once as superuser. Development passwords only; override them outside a laptop.
CREATE ROLE bn_owner LOGIN PASSWORD 'bn_owner_dev';
CREATE ROLE bn_app   LOGIN PASSWORD 'bn_app_dev' NOSUPERUSER NOBYPASSRLS;
CREATE DATABASE bloodnet OWNER bn_owner;
CREATE DATABASE bloodnet_test OWNER bn_owner;
\connect bloodnet
CREATE EXTENSION postgis;
\connect bloodnet_test
CREATE EXTENSION postgis;
