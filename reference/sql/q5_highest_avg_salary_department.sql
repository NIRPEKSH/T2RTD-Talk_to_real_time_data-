-- Q5: Which of those departments has the highest average current salary?
SELECT d.dept_name, ROUND(AVG(s.salary)::numeric, 2) AS avg_salary
FROM hr.dept_emp de
JOIN hr.salaries s    ON s.emp_no = de.emp_no AND s.to_date = DATE '9999-01-01'
JOIN hr.departments d ON d.dept_no = de.dept_no
WHERE de.to_date = DATE '9999-01-01'
GROUP BY d.dept_name
ORDER BY avg_salary DESC, d.dept_name ASC
LIMIT 1;
