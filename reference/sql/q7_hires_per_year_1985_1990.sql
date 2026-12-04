-- Q7: Employees hired each year 1985-1990 inclusive, including people who have since left.
-- Counted from employees.hire_date (not dept_emp, where transfers would double count).
-- Years with zero hires would be missing from a plain GROUP BY; the dataset has hires in
-- every year, and the test suite checks all six years are present.
SELECT EXTRACT(YEAR FROM e.hire_date)::int AS hire_year, COUNT(*) AS hires
FROM hr.employees e
WHERE e.hire_date >= DATE '1985-01-01' AND e.hire_date < DATE '1991-01-01'
GROUP BY hire_year
ORDER BY hire_year;
