import datetime
from sqlalchemy import create_engine, Column, Integer, String, Text, ForeignKey, DateTime, Date, Enum, Boolean, Table
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
import uuid

DATABASE_URL = "sqlite:///./careercompass.db"

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# Helper function to generate UUID strings
def generate_uuid():
    return str(uuid.uuid4())

class User(Base):
    __tablename__ = "users"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    email = Column(String(255), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=True)
    first_name = Column(String(100), nullable=False)
    last_name = Column(String(100), nullable=False)
    avatar_url = Column(Text, nullable=True)
    role = Column(String(50), default="student") # 'student', 'professional', 'admin'
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow)
    
    profile = relationship("UserProfile", uselist=False, back_populates="user", cascade="all, delete-orphan")
    resumes = relationship("Resume", back_populates="user", cascade="all, delete-orphan")
    job_descriptions = relationship("JobDescription", back_populates="user", cascade="all, delete-orphan")
    evolutions = relationship("ResumeEvolution", back_populates="user", cascade="all, delete-orphan")
    mock_interviews = relationship("MockInterview", back_populates="user", cascade="all, delete-orphan")
    coach_chats = relationship("CareerCoachChat", back_populates="user", cascade="all, delete-orphan")
    daily_usages = relationship("UserDailyUsage", back_populates="user", cascade="all, delete-orphan")
    subscriptions = relationship("Subscription", back_populates="user", cascade="all, delete-orphan")
    learning_recommendations = relationship("LearningRecommendation", back_populates="user", cascade="all, delete-orphan")

class UserProfile(Base):
    __tablename__ = "user_profiles"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    college = Column(String(255), nullable=True)
    degree = Column(String(255), nullable=True)
    graduation_year = Column(Integer, nullable=True)
    target_role = Column(String(100), nullable=True)
    github_url = Column(String(255), nullable=True)
    linkedin_url = Column(String(255), nullable=True)
    skills = Column(Text, default="") # Comma-separated list of skills
    experience_level = Column(String(50), default="entry") # 'entry', 'mid', 'senior'
    updated_at = Column(DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow)
    
    user = relationship("User", back_populates="profile")

class Resume(Base):
    __tablename__ = "resumes"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    version_number = Column(Integer, nullable=False)
    filename = Column(String(255), nullable=False)
    file_url = Column(Text, nullable=False)
    raw_text = Column(Text, nullable=False)
    parsed_json = Column(Text, default="{}") # JSON metadata string
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    
    user = relationship("User", back_populates="resumes")
    ats_analyses = relationship("AtsAnalysis", back_populates="resume", cascade="all, delete-orphan")

class JobDescription(Base):
    __tablename__ = "job_descriptions"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    title = Column(String(255), nullable=False)
    company = Column(String(255), nullable=True)
    raw_text = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    
    user = relationship("User", back_populates="job_descriptions")
    ats_analyses = relationship("AtsAnalysis", back_populates="jd", cascade="all, delete-orphan")

class AtsAnalysis(Base):
    __tablename__ = "ats_analyses"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    resume_id = Column(String(36), ForeignKey("resumes.id", ondelete="CASCADE"), nullable=False)
    jd_id = Column(String(36), ForeignKey("job_descriptions.id", ondelete="CASCADE"), nullable=False)
    ats_score = Column(Integer, nullable=False)
    detailed_critique = Column(Text, nullable=False)
    shortlist_probability = Column(Integer, nullable=False)
    strengths = Column(Text, default="[]") # JSON list of strengths
    weaknesses = Column(Text, default="[]") # JSON list of weaknesses
    recruiter_notes = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    
    resume = relationship("Resume", back_populates="ats_analyses")
    jd = relationship("JobDescription", back_populates="ats_analyses")
    skill_gaps = relationship("SkillGap", back_populates="analysis", cascade="all, delete-orphan")

class SkillGap(Base):
    __tablename__ = "skill_gaps"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    ats_analysis_id = Column(String(36), ForeignKey("ats_analyses.id", ondelete="CASCADE"), nullable=False)
    skill_name = Column(String(100), nullable=False)
    gap_description = Column(Text, nullable=True)
    importance_level = Column(String(50), default="recommended") # 'critical', 'recommended', 'optional'
    pre_requisites = Column(Text, default="") # Comma-separated list
    estimated_weeks = Column(Integer, default=1)
    learning_roadmap = Column(Text, default="{}") # JSON steps
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    
    analysis = relationship("AtsAnalysis", back_populates="skill_gaps")
    recommendations = relationship("LearningRecommendation", back_populates="skill_gap", cascade="all, delete-orphan")

class LearningRecommendation(Base):
    __tablename__ = "learning_recommendations"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    skill_gap_id = Column(String(36), ForeignKey("skill_gaps.id", ondelete="SET NULL"), nullable=True)
    title = Column(String(255), nullable=False)
    type = Column(String(50), nullable=False) # 'video', 'book', 'documentation', 'project', 'quiz'
    resource_url = Column(Text, nullable=False)
    provider = Column(String(100), nullable=True) # YouTube, MDN, Coursera, etc.
    description = Column(Text, nullable=True)
    cost = Column(String(50), default="Free")
    status = Column(String(50), default="not_started") # 'not_started', 'in_progress', 'completed'
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow)
    
    user = relationship("User", back_populates="learning_recommendations")
    skill_gap = relationship("SkillGap", back_populates="recommendations")

class ResumeEvolution(Base):
    __tablename__ = "resume_evolutions"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    base_resume_id = Column(String(36), nullable=False)
    compared_resume_id = Column(String(36), nullable=False)
    score_change = Column(Integer, nullable=False) # e.g. +15 or -5
    added_skills = Column(Text, default="") # Comma-separated
    removed_skills = Column(Text, default="") # Comma-separated
    change_summary = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    
    user = relationship("User", back_populates="evolutions")

class MockInterview(Base):
    __tablename__ = "mock_interviews"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    resume_id = Column(String(36), ForeignKey("resumes.id", ondelete="SET NULL"), nullable=True)
    jd_id = Column(String(36), ForeignKey("job_descriptions.id", ondelete="SET NULL"), nullable=True)
    type = Column(String(50), default="hybrid") # 'technical', 'behavioral', 'hybrid'
    overall_score = Column(Integer, nullable=True)
    feedback_summary = Column(Text, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    
    user = relationship("User", back_populates="mock_interviews")
    messages = relationship("InterviewMessage", back_populates="interview", cascade="all, delete-orphan")

class InterviewMessage(Base):
    __tablename__ = "interview_messages"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    mock_interview_id = Column(String(36), ForeignKey("mock_interviews.id", ondelete="CASCADE"), nullable=False)
    sender = Column(String(50), nullable=False) # 'user' or 'assistant'
    message_text = Column(Text, nullable=False)
    audio_url = Column(Text, nullable=True)
    feedback = Column(Text, default="{}") # JSON metadata critique for user answers
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    
    interview = relationship("MockInterview", back_populates="messages")

class CareerCoachChat(Base):
    __tablename__ = "career_coach_chats"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    title = Column(String(255), default="New Conversation")
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow)
    
    user = relationship("User", back_populates="coach_chats")
    messages = relationship("CareerCoachMessage", back_populates="chat", cascade="all, delete-orphan")

class CareerCoachMessage(Base):
    __tablename__ = "career_coach_messages"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    chat_id = Column(String(36), ForeignKey("career_coach_chats.id", ondelete="CASCADE"), nullable=False)
    sender = Column(String(50), nullable=False) # 'user' or 'assistant'
    message_text = Column(Text, nullable=False)
    suggested_skills = Column(Text, default="") # Comma-separated list
    learning_plan_update = Column(Text, default="{}") # JSON structure
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    
    chat = relationship("CareerCoachChat", back_populates="messages")

class UserDailyUsage(Base):
    __tablename__ = "user_daily_usage"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    usage_date = Column(Date, default=datetime.date.today)
    trials_used = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    
    user = relationship("User", back_populates="daily_usages")

class Subscription(Base):
    __tablename__ = "subscriptions"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    tier = Column(String(50), nullable=False) # 'daily', 'monthly', 'yearly'
    status = Column(String(50), default="active") # 'active', 'canceled', 'expired', 'past_due'
    stripe_sub_id = Column(String(255), unique=True, nullable=True)
    current_period_start = Column(DateTime, nullable=False)
    current_period_end = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow)
    
    user = relationship("User", back_populates="subscriptions")

class SystemSettings(Base):
    __tablename__ = "system_settings"
    
    id = Column(String(100), primary_key=True)
    val = Column(Text, nullable=False)
    updated_at = Column(DateTime, default=datetime.datetime.utcnow, onupdate=datetime.datetime.utcnow)

def init_db():
    Base.metadata.create_all(bind=engine)
