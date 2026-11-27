-- Import into your local XAMPP MySQL / MariaDB using phpMyAdmin.
-- Then configure .env and run: python -m flask --app app db upgrade
CREATE DATABASE IF NOT EXISTS workforce_hrms
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;
