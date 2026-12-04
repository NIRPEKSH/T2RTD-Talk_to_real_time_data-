-- T2RTD demo schema (synthetic HR data).
-- Modelled on the shape of the classic "employees" sample schema: six tables with
-- historical from_date/to_date ranges, where to_date = DATE '9999-01-01' marks the
-- current record. Applied by the privileged setup role only.

DROP SCHEMA IF EXISTS hr CASCADE;
CREATE SCHEMA hr;

CREATE TABLE hr.departments (
    dept_no   char(4)      PRIMARY KEY,
    dept_name varchar(40)  NOT NULL UNIQUE
);

CREATE TABLE hr.employees (
    emp_no     integer      PRIMARY KEY,
    birth_date date         NOT NULL,
    first_name varchar(14)  NOT NULL,
    last_name  varchar(16)  NOT NULL,
    gender     char(1)      NOT NULL CHECK (gender IN ('M', 'F')),
    hire_date  date         NOT NULL
);

CREATE TABLE hr.dept_emp (
    emp_no    integer NOT NULL REFERENCES hr.employees(emp_no),
    dept_no   char(4) NOT NULL REFERENCES hr.departments(dept_no),
    from_date date    NOT NULL,
    to_date   date    NOT NULL,
    PRIMARY KEY (emp_no, dept_no, from_date),
    CHECK (from_date < to_date)
);
-- Business rule: at most one current department assignment per employee.
CREATE UNIQUE INDEX dept_emp_one_current ON hr.dept_emp (emp_no) WHERE to_date = DATE '9999-01-01';
CREATE INDEX dept_emp_dept ON hr.dept_emp (dept_no, to_date);

CREATE TABLE hr.dept_manager (
    emp_no    integer NOT NULL REFERENCES hr.employees(emp_no),
    dept_no   char(4) NOT NULL REFERENCES hr.departments(dept_no),
    from_date date    NOT NULL,
    to_date   date    NOT NULL,
    PRIMARY KEY (emp_no, dept_no, from_date),
    CHECK (from_date < to_date)
);
-- Business rule: at most one current manager per department.
CREATE UNIQUE INDEX dept_manager_one_current ON hr.dept_manager (dept_no) WHERE to_date = DATE '9999-01-01';

CREATE TABLE hr.titles (
    emp_no    integer     NOT NULL REFERENCES hr.employees(emp_no),
    title     varchar(50) NOT NULL,
    from_date date        NOT NULL,
    to_date   date        NOT NULL,
    PRIMARY KEY (emp_no, title, from_date),
    CHECK (from_date < to_date)
);
CREATE UNIQUE INDEX titles_one_current ON hr.titles (emp_no) WHERE to_date = DATE '9999-01-01';

CREATE TABLE hr.salaries (
    emp_no    integer NOT NULL REFERENCES hr.employees(emp_no),
    salary    integer NOT NULL CHECK (salary > 0),   -- annual gross, whole US dollars
    from_date date    NOT NULL,
    to_date   date    NOT NULL,
    PRIMARY KEY (emp_no, from_date),
    CHECK (from_date < to_date)
);
CREATE UNIQUE INDEX salaries_one_current ON hr.salaries (emp_no) WHERE to_date = DATE '9999-01-01';

-- Reviewed semantic views that encode the "current" business definitions once.
CREATE VIEW hr.current_dept_emp AS
    SELECT emp_no, dept_no, from_date
    FROM hr.dept_emp
    WHERE to_date = DATE '9999-01-01';

CREATE VIEW hr.current_salaries AS
    SELECT emp_no, salary, from_date
    FROM hr.salaries
    WHERE to_date = DATE '9999-01-01';

COMMENT ON SCHEMA hr IS 'Synthetic HR demo data for T2RTD. Not real people.';
COMMENT ON COLUMN hr.salaries.salary IS 'Annual gross salary in whole US dollars';
