# SizzleLog - BBQ Business Management System

SizzleLog is a barbecue business management system developed using Python, Streamlit, and Supabase. It helps manage daily business operations, including sales, stock preparation, leftovers, expenses, products, and user accounts.

## Link to Project Paper

[View the Project Paper](https://docs.google.com/document/d/1TKd_S697xPyPfKUbfvTDwxTw9iHKeVHI/edit)

## Team Members and Roles

| Name | Role | GitHub Username |
|---|---|---|
| Anilynn Pangca | Backend Lead and Frontend Lead | @aninipotbee |
| Kent Sungahid | Database Lead | @Kezrah21 |
| Psalm Esther Nissi Waslo | Design Documenter and Database/Code Contributor | @Sammyy143 |
| Jenica Vallente | Paper Lead, QA Tester, and Code Contributor | @Jenicagem22 |
| Daisy Mantalaba | Documentation Reviewer | No GitHub account |

## Setup and Running Locally

### Prerequisites

- Python installed
- Git installed
- Internet connection

### 1. Clone the Repository

```bash
git clone https://github.com/aninipotbee/SizzleLog_G7.git
cd SizzleLog_G7
```

### 2. Set Up the Virtual Environment

**Windows (PowerShell):**

```powershell
python -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

**macOS/Linux:**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Install Dependencies

**Windows:**

```powershell
python -m pip install -r requirements.txt
```

**macOS/Linux:**

```bash
python3 -m pip install -r requirements.txt
```

### 4. Configure Supabase

**The Supabase project URL and API key are already provided in the repository's `.env.example` file.** You do not need to create a new Supabase project or manually obtain another set of credentials.

To configure the application:

1. Locate the `.env.example` file in the project folder.
2. Create a copy of that file.
3. Rename the copied file to `.env`.
4. Keep the provided Supabase configuration values in the new `.env` file.

The configuration should contain:

```env
SUPABASE_URL=your_provided_supabase_project_url
SUPABASE_KEY=your_provided_supabase_api_key
```

The values are already supplied in `.env.example`. Do not replace them with placeholders if the actual values are present.

**Important:** Keep `.env` private. Do not upload or commit it to GitHub. The `.env.example` file should remain in the repository as the configuration template.

### 5. Run the Application

**Windows:**

```powershell
python -m streamlit run app.py --server.port 8001
```

**macOS/Linux:**

```bash
python3 -m streamlit run app.py --server.port 8001
```

Open the application in your browser:

```text
http://localhost:8001
```

## Test Accounts

Use the following accounts to access the application:

| Role | Email | Password |
|---|---|---|
| Owner | demoowner1@sizzlelog.com | owner1 |
| Helper | demohelper1@sizzlelog.com | worker1 |

### Account Permissions

**Owner**
- Access the dashboard and business overview.
- Manage daily stock preparation and closing.
- View and manage sales.
- Manage expenses and products.
- Generate business reports.
- Manage user accounts.

**Helper**
- Access the sales counter.
- Process customer transactions.
- Issue customer receipts.
- End sales for the day.
- View personal transaction records.

## Features

- **Dashboard:** Displays an overview of daily business operations, sales, expenses, and stock status.
- **Sales Management:** Records customer transactions, calculates change, and generates receipts.
- **Preparation Management:** Tracks daily product preparation and suggested quantities.
- **Leftovers Management:** Records remaining stock and tracks unsold products.
- **Expense Management:** Tracks business expenses and expense categories.
- **Reports Management:** Generates sales, expense, and net earnings summaries, tracks product performance, and supports CSV downloads.
- **Product Management:** Manages products, categories, selling prices, and sales status.
- **User Management:** Allows the owner to manage user accounts and roles.
- **Role-Based Access:** Separates Owner and Helper permissions.

## Project Structure

```text
SizzleLog_G7/
│
├── .streamlit/
│   └── config.toml
│
├── assets/
│   ├── 1.jpg
│   ├── 1login-bg.jpg
│   ├── hero_bbq.jpg
│   ├── login-bg.jpg
│   ├── logo.png
│   └── style.css
│
├── database/
│   └── schema.sql
│
├── .env.example
├── .gitignore
├── app.py
├── app_backup.py
├── check_contrast.py
├── requirements.txt
└── README.md
```

## Important Notes

- The provided Supabase project and configuration are already included in `.env.example`.
- Do not create a new Supabase project when using the provided configuration.
- The application connects to the existing Supabase database. It does not automatically create database tables.
- The database schema is available in `database/schema.sql`.
- Keep your `.env` file private and never commit it to the repository.
- The demonstration accounts are intended for testing purposes only. Do not use real or sensitive business information with publicly shared demo credentials.

## Repository

GitHub: https://github.com/aninipotbee/SizzleLog_G7
