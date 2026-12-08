-- Legacy PagerMon v0.3.13 SQLite schema + knex seed data.
-- Made from legacy/server: knex migrate:latest && knex seed:run
-- (NODE_ENV=test). Tables the import reads only.

CREATE TABLE `capcodes` (`id` integer not null primary key autoincrement, `address` varchar(255) not null, `alias` text not null, `agency` text, `icon` text, `color` text, `pluginconf` text, `ignore` integer default '0');
CREATE TABLE `messages` (`id` integer not null primary key autoincrement, `address` varchar(255) not null, `message` text not null, `source` text not null, `timestamp` integer, `alias_id` integer, foreign key(`alias_id`) references `capcodes`(`id`));
CREATE TABLE `users` (`id` integer not null primary key autoincrement, `givenname` varchar(255) not null, `surname` varchar(255), `username` varchar(32) not null, `password` varchar(255) not null, `email` varchar(255) not null, `role` text check (`role` in ('admin', 'user')) not null default 'user', `status` text check (`status` in ('active', 'disabled')) not null default 'disabled', `lastlogondate` datetime);
CREATE TABLE `knex_migrations` (`id` integer not null primary key autoincrement, `name` varchar(255), `batch` integer, `migration_time` datetime);
CREATE UNIQUE INDEX `cc_pk_idx` on `capcodes` (`id`, `address`);
CREATE INDEX `msg_index` on `messages` (`address`, `id`);
CREATE INDEX `msg_alias` on `messages` (`id`, `alias_id`);
CREATE INDEX `msg_timestamp` on `messages` (`timestamp`, `alias_id`);
CREATE UNIQUE INDEX `users_username_unique` on `users` (`username`);
CREATE UNIQUE INDEX `users_email_unique` on `users` (`email`);
INSERT INTO capcodes (id, address, alias, agency, icon, color, pluginconf, ignore) VALUES (1, '1234567', 'Fire Brigade', 'FIRE', 'fire', 'red', NULL, 0);
INSERT INTO capcodes (id, address, alias, agency, icon, color, pluginconf, ignore) VALUES (2, '1234568', 'Ambulance 1', 'AMBULANCE', 'ambulance', 'green', NULL, 0);
INSERT INTO capcodes (id, address, alias, agency, icon, color, pluginconf, ignore) VALUES (3, '1234569', 'Police Station', 'POLICE', 'gavel', 'blue', NULL, 0);
INSERT INTO capcodes (id, address, alias, agency, icon, color, pluginconf, ignore) VALUES (4, '1234570', 'Ignore Capcode', 'IGNORE', '', '', NULL, 1);
INSERT INTO messages (id, address, message, source, timestamp, alias_id) VALUES (1, '1234567', 'This is a Test Message to Address 1234567', 'Client 1', 1529487722, NULL);
INSERT INTO messages (id, address, message, source, timestamp, alias_id) VALUES (2, '1234567', 'This is another Test Message to Address 1234567', 'Client 2', 1529488007, NULL);
INSERT INTO messages (id, address, message, source, timestamp, alias_id) VALUES (3, '1234568', 'This is a Test Message to Address 1234568', 'Client 1', 1529489509, NULL);
INSERT INTO messages (id, address, message, source, timestamp, alias_id) VALUES (4, '1234569', 'This is a Test Message to Address 1234569', 'Client 3', 1529495672, NULL);
INSERT INTO messages (id, address, message, source, timestamp, alias_id) VALUES (5, '1234570', 'This is a Test Message to Address 1234570', 'Client 4', 1529494321, NULL);
INSERT INTO users (id, givenname, surname, username, password, email, role, status, lastlogondate) VALUES (2, 'Active', 'User', 'useractive', '$2a$08$De/aXnQkZIEbQ9p8J22tHuzLltqIbsAxE2CGgRMPLaaIwwHmVrpsu', 'none1@none.com', 'user', 'active', NULL);
INSERT INTO users (id, givenname, surname, username, password, email, role, status, lastlogondate) VALUES (3, 'Active', 'Admin', 'adminactive', '$2a$08$De/aXnQkZIEbQ9p8J22tHuzLltqIbsAxE2CGgRMPLaaIwwHmVrpsu', 'none2@none.com', 'admin', 'active', NULL);
INSERT INTO users (id, givenname, surname, username, password, email, role, status, lastlogondate) VALUES (4, 'Disabled', 'Admin', 'admindisabled', '$2a$08$De/aXnQkZIEbQ9p8J22tHuzLltqIbsAxE2CGgRMPLaaIwwHmVrpsu', 'none3@none.com', 'admin', 'disabled', NULL);
INSERT INTO knex_migrations (id, name, batch, migration_time) VALUES (1, '20190322204646_create_capcodes_table.js', 1, 1796728730941);
INSERT INTO knex_migrations (id, name, batch, migration_time) VALUES (2, '20190322204706_create_messages_table.js', 1, 1796728730947);
INSERT INTO knex_migrations (id, name, batch, migration_time) VALUES (3, '20190322204710_create_indexes_triggers.js', 1, 1796728730948);
INSERT INTO knex_migrations (id, name, batch, migration_time) VALUES (4, '20190425225205_sqlite_triggers.js', 1, 1796728730950);
INSERT INTO knex_migrations (id, name, batch, migration_time) VALUES (5, '20191119112846_update_capcodes_oracle.js', 1, 1796728730950);
INSERT INTO knex_migrations (id, name, batch, migration_time) VALUES (6, '20191119112846_update_messages_oracle.js', 1, 1796728730951);
INSERT INTO knex_migrations (id, name, batch, migration_time) VALUES (7, '20191201112846_search_idx_oracle.js', 1, 1796728730951);
INSERT INTO knex_migrations (id, name, batch, migration_time) VALUES (8, '20200507165756_messages_foreignkey_fix.js', 1, 1796728730952);
INSERT INTO knex_migrations (id, name, batch, migration_time) VALUES (9, '20200510210059_create_users_table.js', 1, 1796728730954);
