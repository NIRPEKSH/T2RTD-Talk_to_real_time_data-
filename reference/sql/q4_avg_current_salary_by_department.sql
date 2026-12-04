-- Q4: Average current annual salary per department, currently assigned employees only,
-- rounded to 2 dp, highest first. Both filters use the 9999-01-01 marker; each side has at
-- most one row per emp_no, so the join cannot duplicate people.
SELECT d.dept_name, ROUND(AVG(s.salary)::numeric, 2) AS avg_salary
FROM hr.dept_emp de
JOIN hr.salaries s    ON s.emp_no = de.emp_no AND s.to_date = DATE '9999-01-01'
JOIN hr.departments d ON d.dept_no = de.dept_no
WHERE de.to_date = DATE '9999-01-01'
GROUP BY d.dept_name
ORDER BY avg_salary DESC, d.dept_name ASC;
