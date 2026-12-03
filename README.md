# SizzleLog - BBQ Business Management System

SizzleLog is a web-based BBQ Business Management System developed using **Python 3.14.7, Streamlit, and Supabase**. It is designed to help manage the daily operations of a barbecue business, including stock preparation, sales transactions, leftovers, expenses, and product management.

## Link to the Paper

[View the SizzleLog Research Paper](https://docs.google.com/document/d/1TKd_S697xPyPfKUbfvTDwxTw9iHKeVHI/edit)

The research paper contains the system's business rules, database design, and data dictionary used as references during development.

## Team Members

| Name | Role | GitHub Username |
| :--- | :--- | :--- |
| Anilynn Pangca | Backend Lead and Frontend Lead (Streamlit application, business-rule checks, login and roles, UI and styles) | @aninipot |
| Kent Ezra | Database Lead (database schema, setup script, constraints, and data consistency) | @Kezrag21 |
| Psalm Esther Nissi Waslo | Design Documenter and Database/Code Contributor (ERDs, data dictionary, schema, and application development) | @Sammy143 |
| Jenica Vallente | Paper Lead, QA Tester, and Code Contributor (written paper sections and application code) | @Jenicagem22 |
| Daisy Mantalaba | Documentation Reviewer (verifying README setup instructions) | @Dc |

## Setup and Running Locally

Follow the instructions below to install and run SizzleLog on your local machine.

### Prerequisites

Make sure you have installed the following:

- Python **3.14.7**
- Git
- Visual Studio Code (recommended)
- A Supabase account and project

### Step 1: Clone the Repository

Open PowerShell or your terminal and run:

```bash
git clone https://github.com/aninipotbee/SizzleLog_G7.git
cd SizzleLog_G7
```

### Step 2: Create and Activate a Virtual Environment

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

### Step 3: Install Dependencies

Make sure your virtual environment is activated before installing the required packages.

**Windows:**

```powershell
python -m pip install -r requirements.txt
```

**macOS/Linux:**

```bash
python3 -m pip install -r requirements.txt
```

### Step 4: Configure Environment Variables

Create a `.env` file in the root project folder, in the same directory as `app.py`.

Add the required Supabase configuration:

```env
SUPABASE_URL=your_supabase_project_url
SUPABASE_KEY=your_supabase_key
```

Replace the example values with the credentials from your Supabase project.

**Important:** Never upload your actual `.env` file, Supabase keys, or database passwords to GitHub.

### Step 5: Set Up the Supabase Database

SizzleLog connects to existing Supabase database tables. The application does not automatically create the database tables.

If the database has not yet been configured:

1. Open your Supabase project.
2. Navigate to the **SQL Editor**.
3. Open the `database/schema.sql` file from the cloned project.
4. Copy its SQL contents into the Supabase SQL Editor.
5. Run the SQL script to create the required database tables, constraints, triggers, and policies.
6. Verify that the database setup completes successfully.

Make sure the database is ready before running the application.

### Step 6: Create the First Owner Account

The first Owner account must be created before accessing the Owner-only pages, including User Management.

1. Open your Supabase project.
2. Navigate to **Authentication → Users**.
3. Create a user with a test email and password.
4. Copy the newly created user's UUID.
5. Open the Supabase SQL Editor.
6. Create the corresponding profile in the `app_user` table using the same UUID, a username, and the role value `owner`.
7. Make sure the profile is active.

The `user_id` in `app_user` must match the UUID of the Supabase Authentication user.

### Step 7: Run the Application

Make sure your virtual environment is activated and your `.env` file is configured.

**Windows:**

```powershell
python -m streamlit run app.py --server.port 8001
```

**macOS/Linux:**

```bash
python3 -m streamlit run app.py --server.port 8001
```

Once the application starts, open the following address in your browser:

```text
http://localhost:8001
```

Log in using the email and password of your Supabase Authentication account.

## Test Accounts

SizzleLog uses Supabase Authentication and role-based access for two account types:

- **Owner (`owner`)** - Can access the Overview, Preparation, Sales, Leftovers, Expenses, Products, and User Management pages.
- **Cashier (`cashier`)** - Can access the Sales Counter and My Transactions pages.

### Creating Additional Test Accounts

After logging in using the first Owner account:

1. Open your Supabase project.
2. Navigate to **Authentication → Users**.
3. Create a test user using a test email and password.
4. Copy the newly created user's UUID.
5. Log in to SizzleLog using the Owner account.
6. Open **User Management** from the sidebar.
7. Under **Link a Supabase Auth User**, enter the user's UUID, username, and full name.
8. Select the appropriate role (`cashier` or `owner`).
9. Click **Add User Profile**.

The application links the Supabase Authentication account to the corresponding SizzleLog profile. The User Management page does not create or store passwords.

**Important Notes:**
- Use test accounts and test data when demonstrating the application.
- Never publish actual passwords, private Supabase keys, or database credentials in this README.
- Create the first Owner account before testing Owner-only features.
- Cashier accounts should only have access to the pages permitted by their assigned role.

## Features

### 1. Authentication and Role-Based Access
- Secure login using Supabase Authentication.
- Role-based access for Owner and Cashier accounts.
- Allows the Owner to manage user profiles and account status.

### 2. Overview Dashboard
- Displays important business information.
- Provides a summary of daily operations and transactions.

### 3. Prepare Stock
- Records daily product preparation.
- Helps monitor the quantity of products prepared for selling.

### 4. Sales and Point of Sale (POS)
- Displays available products and their prices.
- Allows users to record customer purchases.
- Automatically calculates transaction totals.
- Saves sales records and transaction details.

### 5. Close Stock and Leftovers
- Records remaining products at the end of the business day.
- Helps monitor leftover quantities.
- Supports daily stock monitoring.

### 6. Expenses
- Records daily business expenses.
- Organizes expenses by category.
- Helps monitor business spending.

### 7. Products
- Allows the Owner to manage products and their prices.
- Supports product category management.

### 8. User Management
- Displays registered user profiles.
- Links Supabase Authentication accounts to SizzleLog profiles.
- Allows the Owner to change account status.
- Supports Owner and Cashier roles.

### 9. My Transactions
- Allows Cashiers to view their recorded transactions.

## Project Structure

```text
SizzleLog/
│
├── app.py
├── requirements.txt
├── README.md
├── .env.example
├── .env
├── .gitignore
│
├── database/
│   └── schema.sql
│
├── assets/
│   ├── style.css
│   ├── logo
