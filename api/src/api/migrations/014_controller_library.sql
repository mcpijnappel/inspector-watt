-- The controller library: MCUs (bare chips), modules built on an MCU, and dev boards built on a module or an MCU, in
-- one table so a project's controller can later point at any of them. based_on: the entry it is built on (an MCU
-- can't be deleted while a module or board is built on it). body: the GPIOs with what each can do (MCU), the pads
-- (module) or the pins, power inputs, USB, flash and onboard parts (dev board). source: built-in, you or agent;
-- checked: a person compared it with the maker's pages.
CREATE TABLE controller_types (
    id SERIAL PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('mcu', 'module', 'board')),
    name TEXT NOT NULL,
    based_on INT REFERENCES controller_types (id) ON DELETE RESTRICT,
    body JSONB NOT NULL,
    source TEXT NOT NULL DEFAULT 'you',
    agent TEXT,
    checked BOOLEAN NOT NULL DEFAULT false,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK ((kind = 'mcu') = (based_on IS NULL))
);
CREATE UNIQUE INDEX controller_types_name ON controller_types (lower(name));
CREATE INDEX controller_types_based_on ON controller_types (based_on);
