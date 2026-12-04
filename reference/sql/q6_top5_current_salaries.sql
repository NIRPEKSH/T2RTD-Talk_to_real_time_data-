-- Q6: Five highest-paid currently assigned employees; salary ties broken by emp_no ascending.
SELECT e.emp_no, e.first_name, e.last_name, d.dept_name, s.salary
FROM hr.dept_emp de
JOIN hr.employees e   ON e.emp_no = de.emp_no
JOIN hr.salaries s    ON s.emp_no = de.emp_no AND s.to_date = DATE '9999-01-01'
JOIN hr.departments d ON d.dept_no = de.dept_no
WHERE de.to_date = DATE '9999-01-01'
ORDER BY s.salary DESC, e.emp_no ASC
LIMIT 5;
