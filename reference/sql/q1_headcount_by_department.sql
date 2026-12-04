-- Q1: How many people currently work in each department? Largest first.
-- Current = dept_emp.to_date = '9999-01-01' (one row per current employee, enforced by index).
-- Tie-break: dept_name ascending.
SELECT d.dept_name, COUNT(*) AS employee_count
FROM hr.dept_emp de
JOIN hr.departments d ON d.dept_no = de.dept_no
WHERE de.to_date = DATE '9999-01-01'
GROUP BY d.dept_name
ORDER BY employee_count DESC, d.dept_name ASC;
