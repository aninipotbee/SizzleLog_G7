import os

import streamlit as st
from dotenv import load_dotenv
from supabase import create_client

# Load Supabase credentials
load_dotenv(override=True)

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

st.set_page_config(
    page_title="SizzleLog",
    page_icon="🔥",
    layout="wide"
)

# Initialize application
st.title("🔥 SizzleLog")
st.caption("Barbecue Business Management System")

if not SUPABASE_URL or not SUPABASE_KEY:
    st.error("Supabase credentials are missing. Check your .env file.")
    st.stop()

try:
    supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
except Exception as e:
    st.error(f"Could not initialize Supabase: {e}")
    st.stop()


# LOGIN PAGE
if "user" not in st.session_state:
    st.subheader("Welcome Back!")
    st.write("Log in to access your SizzleLog account.")

    with st.form("login_form"):
        email = st.text_input("Email Address")
        password = st.text_input("Password", type="password")
        login_button = st.form_submit_button(
            "Log In",
            use_container_width=True
        )

    if login_button:
        if not email or not password:
            st.warning("Please enter your email and password.")
        else:
            try:
                response = supabase.auth.sign_in_with_password({
                    "email": email,
                    "password": password
                })

                user = response.user

                if not user:
                    st.error("Login failed. Please check your credentials.")
                    st.stop()

                # Retrieve the user's application profile
                profile_response = (
                    supabase.table("app_user")
                    .select("*")
                    .eq("user_id", user.id)
                    .limit(1)
                    .execute()
                )

                profiles = profile_response.data

                if not profiles:
                    supabase.auth.sign_out()
                    st.error("No SizzleLog profile was found for this account.")
                    st.stop()

                profile = profiles[0]

                if not profile["is_active"]:
                    supabase.auth.sign_out()
                    st.error("This account is inactive. Contact the owner.")
                    st.stop()

                st.session_state["user"] = profile
                st.session_state["supabase"] = supabase

                st.rerun()

            except Exception as e:
                st.error(f"Login error: {e}"
                )

# DASHBOARD AFTER LOGIN
else:
    user = st.session_state["user"]

    st.success(f"Welcome, {user['full_name'] or user['username']}!")

    st.write(f"**Username:** {user['username']}")
    st.write(f"**Role:** {user['role'].capitalize()}")

    st.divider()

    if user["role"] == "owner":
        st.subheader("Owner Dashboard")
        st.write("You are logged in as the system administrator.")

    elif user["role"] == "cashier":
        st.subheader("Cashier Dashboard")
        st.write("You are logged in as a staff member.")

    if st.button("Log Out"):
        st.session_state["supabase"].auth.sign_out()
        del st.session_state["user"]
        del st.session_state["supabase"]
        st.rerun()