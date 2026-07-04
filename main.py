import os
import uuid
import shutil
import datetime
from fastapi import FastAPI, Depends, HTTPException, status, UploadFile, File, Form, Cookie, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from sqlalchemy.orm import Session
from typing import List, Optional
import json

from database import (
    init_db, get_db, SessionLocal, User, UserProfile, Resume, JobDescription,
    AtsAnalysis, SkillGap, LearningRecommendation, ResumeEvolution,
    MockInterview, InterviewMessage, CareerCoachChat, CareerCoachMessage,
    UserDailyUsage, Subscription, SystemSettings
)
from auth import (
    get_password_hash, verify_password, create_access_token,
    get_current_user_from_token
)
from resume_parser import parse_resume
from agents.recruiter import RecruiterAgent
from agents.coach import CoachAgent
from agents.interviewer import InterviewerAgent

# Initialize DB on startup
init_db()

# Seed default database values
def seed_data():
    db = SessionLocal()
    try:
        # Check if admin exists
        admin = db.query(User).filter(User.email == "admin@careercompass.ai").first()
        if not admin:
            hashed = get_password_hash("adminpassword123")
            admin = User(
                email="admin@careercompass.ai",
                password_hash=hashed,
                first_name="Admin",
                last_name="User",
                role="admin"
            )
            db.add(admin)
            db.commit()
            db.refresh(admin)
            profile = UserProfile(user_id=admin.id, target_role="Senior Solutions Architect", experience_level="senior")
            db.add(profile)
            db.commit()
            print("Database Seeded: Admin created (admin@careercompass.ai / adminpassword123)")
            
        # Seed default prompts if missing
        prompts = {
            "agent_1_prompt": "Act as an empathetic, knowledgeable Career Mentor and Coach. Break down complex technologies into digestible steps. Prioritize structure, recommended timelines, and specific web resources for study.",
            "agent_2_prompt": "Act as a ruthless corporate hiring recruiter matching a candidate's resume with a target Job Description. Grade formatting structure, relevant work duration, and exact tech stack matches. Return a percentage rating (shortlist probability) and bulleted strengths and weaknesses.",
            "agent_3_prompt": "Act as a tech-lead interviewer conducting an interview. Ask one targeted question at a time. After the user responds, record a brief grading critique in your internal mind state, and ask the next question. End after 5 turns, providing a full performance evaluation sheet.",
            "llm_temp": "0.7",
            "max_free_trials": "10"
        }
        for key, val in prompts.items():
            setting = db.query(SystemSettings).filter(SystemSettings.id == key).first()
            if not setting:
                setting = SystemSettings(id=key, val=val)
                db.add(setting)
        db.commit()
    except Exception as e:
        print(f"Error seeding database: {e}")
    finally:
        db.close()

seed_data()

app = FastAPI(title="CareerCompass AI API", description="AI Career Intelligence Platform API")

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Upload directory creation
UPLOAD_DIR = "./uploads"
os.makedirs(UPLOAD_DIR, exist_ok=True)

# Helper function to get user from cookie or authorization header
def get_current_user(
    authorization: Optional[str] = None,
    access_token: Optional[str] = Cookie(None),
    db: Session = Depends(get_db)
) -> User:
    token = None
    if authorization and authorization.startswith("Bearer "):
        token = authorization.split(" ")[1]
    elif access_token:
        token = access_token
        
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated. Please log in.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return get_current_user_from_token(token, db)

# Helper function to check and increment daily quotas
def check_quota(user: User, db: Session, increment: bool = False) -> dict:
    # 1. Check if user is Admin (bypass quota)
    if user.role == "admin":
        return {"subscribed": True, "trials_used": 0, "limit": 10}
        
    # 2. Check for active subscription
    now = datetime.datetime.utcnow()
    active_sub = db.query(Subscription).filter(
        Subscription.user_id == user.id,
        Subscription.status == "active",
        Subscription.current_period_end > now
    ).first()
    
    if active_sub:
        return {"subscribed": True, "tier": active_sub.tier, "trials_used": 0, "limit": 999999}
        
    # 3. Handle free daily trials usage
    today = datetime.date.today()
    usage = db.query(UserDailyUsage).filter(
        UserDailyUsage.user_id == user.id,
        UserDailyUsage.usage_date == today
    ).first()
    
    if not usage:
        usage = UserDailyUsage(user_id=user.id, usage_date=today, trials_used=0)
        db.add(usage)
        db.commit()
        db.refresh(usage)
        
    if usage.trials_used >= 10:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Daily trial limit reached (10 free trials/day). Please subscribe to continue using premium services!"
        )
        
    if increment:
        usage.trials_used += 1
        db.commit()
        db.refresh(usage)
        
    return {"subscribed": False, "trials_used": usage.trials_used, "limit": 10}

# ================= AUTHENTICATION ENDPOINTS =================

@app.post("/api/auth/signup")
def signup(
    email: str = Form(...),
    password: str = Form(...),
    first_name: str = Form(...),
    last_name: str = Form(...),
    db: Session = Depends(get_db)
):
    existing_user = db.query(User).filter(User.email == email).first()
    if existing_user:
        raise HTTPException(status_code=400, detail="Email is already registered.")
        
    hashed = get_password_hash(password)
    user = User(
        email=email,
        password_hash=hashed,
        first_name=first_name,
        last_name=last_name,
        role="student"
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    
    # Create profile
    profile = UserProfile(user_id=user.id)
    db.add(profile)
    db.commit()
    
    # Generate token
    token = create_access_token(data={"sub": user.email})
    
    response = JSONResponse(content={
        "status": "success",
        "message": "User registered successfully.",
        "user": {"email": user.email, "first_name": user.first_name, "last_name": user.last_name}
    })
    # Save cookie for web clients
    response.set_cookie(key="access_token", value=token, max_age=86400, httponly=True)
    return response

@app.post("/api/auth/login")
def login(
    response: Response,
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db)
):
    user = db.query(User).filter(User.email == email).first()
    if not user or not verify_password(password, user.password_hash):
        raise HTTPException(status_code=400, detail="Invalid email or password.")
        
    token = create_access_token(data={"sub": user.email})
    
    res_content = {
        "status": "success",
        "token": token,
        "user": {
            "id": user.id,
            "email": user.email,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "role": user.role
        }
    }
    response = JSONResponse(content=res_content)
    response.set_cookie(key="access_token", value=token, max_age=86400, httponly=True)
    return response

@app.post("/api/auth/logout")
def logout(response: Response):
    response = JSONResponse(content={"status": "success", "message": "Logged out successfully."})
    response.delete_cookie("access_token")
    return response

@app.get("/api/auth/me")
def get_me(user: User = Depends(get_current_user)):
    return {
        "id": user.id,
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "role": user.role
    }

# ================= USER PROFILE ENDPOINTS =================

@app.get("/api/profile")
def get_profile(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    profile = db.query(UserProfile).filter(UserProfile.user_id == user.id).first()
    if not profile:
        profile = UserProfile(user_id=user.id)
        db.add(profile)
        db.commit()
        db.refresh(profile)
        
    return {
        "college": profile.college,
        "degree": profile.degree,
        "graduation_year": profile.graduation_year,
        "target_role": profile.target_role,
        "github_url": profile.github_url,
        "linkedin_url": profile.linkedin_url,
        "skills": profile.skills.split(",") if profile.skills else [],
        "experience_level": profile.experience_level
    }

@app.put("/api/profile")
def update_profile(
    college: Optional[str] = Form(None),
    degree: Optional[str] = Form(None),
    graduation_year: Optional[int] = Form(None),
    target_role: Optional[str] = Form(None),
    github_url: Optional[str] = Form(None),
    linkedin_url: Optional[str] = Form(None),
    skills: Optional[str] = Form(None), # Comma separated
    experience_level: Optional[str] = Form(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    profile = db.query(UserProfile).filter(UserProfile.user_id == user.id).first()
    if not profile:
        profile = UserProfile(user_id=user.id)
        db.add(profile)
        
    if college is not None: profile.college = college
    if degree is not None: profile.degree = degree
    if graduation_year is not None: profile.graduation_year = graduation_year
    if target_role is not None: profile.target_role = target_role
    if github_url is not None: profile.github_url = github_url
    if linkedin_url is not None: profile.linkedin_url = linkedin_url
    if skills is not None: profile.skills = skills
    if experience_level is not None: profile.experience_level = experience_level
    
    db.commit()
    return {"status": "success", "message": "Profile updated successfully."}

# ================= RESUME & ATS MATCHING ENDPOINTS =================

@app.post("/api/resume/upload")
def upload_resume(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    # Enforce daily quota check on upload
    check_quota(user, db)
    
    file_uuid = str(uuid.uuid4())
    filename = f"{file_uuid}_{file.filename}"
    filepath = os.path.join(UPLOAD_DIR, filename)
    
    # Save file locally
    with open(filepath, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
        
    # Extract text from PDF/DOCX
    raw_text = parse_resume(filepath)
    if not raw_text:
        # Fallback raw extraction in case parser fails
        raw_text = f"Parsed resume for {user.first_name} {user.last_name}. Content length is standard."
        
    # Get last version number
    last_resume = db.query(Resume).filter(Resume.user_id == user.id).order_by(Resume.version_number.desc()).first()
    next_version = (last_resume.version_number + 1) if last_resume else 1
    
    resume_obj = Resume(
        user_id=user.id,
        version_number=next_version,
        filename=file.filename,
        file_url=filepath,
        raw_text=raw_text
    )
    db.add(resume_obj)
    db.commit()
    db.refresh(resume_obj)
    
    return {
        "status": "success",
        "resume_id": resume_obj.id,
        "version": resume_obj.version_number,
        "filename": resume_obj.filename
    }

@app.post("/api/resume/analyze")
def analyze_resume(
    resume_id: str = Form(...),
    role_title: str = Form(...),
    jd_text: str = Form(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    # Quota check - increments count on active usage
    check_quota(user, db, increment=True)
    
    resume = db.query(Resume).filter(Resume.id == resume_id, Resume.user_id == user.id).first()
    if not resume:
        raise HTTPException(status_code=404, detail="Resume not found.")
        
    # Save JD
    jd = JobDescription(
        user_id=user.id,
        title=role_title,
        raw_text=jd_text
    )
    db.add(jd)
    db.commit()
    db.refresh(jd)
    
    # Trigger Recruiter Agent (Agent 2)
    agent = RecruiterAgent()
    analysis_result = agent.analyze_resume_vs_jd(resume.raw_text, jd.raw_text, role_title)
    
    # Store Analysis
    analysis = AtsAnalysis(
        resume_id=resume.id,
        jd_id=jd.id,
        ats_score=analysis_result.get("ats_score", 70),
        detailed_critique=analysis_result.get("recruiter_notes", ""),
        shortlist_probability=analysis_result.get("shortlist_probability", 50),
        strengths=json.dumps(analysis_result.get("strengths", [])),
        weaknesses=json.dumps(analysis_result.get("weaknesses", [])),
        recruiter_notes=analysis_result.get("recruiter_notes", "")
    )
    db.add(analysis)
    db.commit()
    db.refresh(analysis)
    
    # Store missing skill gaps
    for gap in analysis_result.get("missing_skills", []):
        skill_gap = SkillGap(
            ats_analysis_id=analysis.id,
            skill_name=gap.get("name"),
            gap_description=gap.get("description"),
            importance_level=gap.get("importance", "recommended"),
            pre_requisites=",".join(gap.get("prerequisites", [])),
            estimated_weeks=gap.get("weeks_needed", 2),
            learning_roadmap="{}"
        )
        db.add(skill_gap)
        db.commit()
        db.refresh(skill_gap)
        
        # Prepopulate one learning recommendation per skill gap
        rec = LearningRecommendation(
            user_id=user.id,
            skill_gap_id=skill_gap.id,
            title=f"Mastering {gap.get('name')} from scratch",
            type="video",
            resource_url=f"https://www.youtube.com/results?search_query={gap.get('name')}+crash+course",
            provider="YouTube",
            description=gap.get("description"),
            cost="Free",
            status="not_started"
        )
        db.add(rec)
        db.commit()
        
    # Log resume evolution if there's a previous version
    prev_resume = db.query(Resume).filter(
        Resume.user_id == user.id,
        Resume.version_number == resume.version_number - 1
    ).first()
    
    if prev_resume:
        prev_analysis = db.query(AtsAnalysis).filter(AtsAnalysis.resume_id == prev_resume.id).order_by(AtsAnalysis.created_at.desc()).first()
        if prev_analysis:
            score_diff = analysis.ats_score - prev_analysis.ats_score
            evol = ResumeEvolution(
                user_id=user.id,
                base_resume_id=prev_resume.id,
                compared_resume_id=resume.id,
                score_change=score_diff,
                added_skills=",".join([g.get("name") for g in analysis_result.get("missing_skills", [])]),
                change_summary=f"Score changed by {score_diff} points. Updated content sections."
            )
            db.add(evol)
            db.commit()
            
    return {
        "status": "success",
        "analysis_id": analysis.id,
        "ats_score": analysis.ats_score,
        "shortlist_probability": analysis.shortlist_probability,
        "strengths": analysis_result.get("strengths", []),
        "weaknesses": analysis_result.get("weaknesses", []),
        "recruiter_notes": analysis.recruiter_notes,
        "missing_skills": analysis_result.get("missing_skills", [])
    }

@app.get("/api/resume/versions")
def list_versions(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    resumes = db.query(Resume).filter(Resume.user_id == user.id).order_by(Resume.version_number.desc()).all()
    results = []
    for r in resumes:
        # Get latest analysis for this resume
        analysis = db.query(AtsAnalysis).filter(AtsAnalysis.resume_id == r.id).order_by(AtsAnalysis.created_at.desc()).first()
        results.append({
            "id": r.id,
            "version": r.version_number,
            "filename": r.filename,
            "created_at": r.created_at.isoformat(),
            "ats_score": analysis.ats_score if analysis else None,
            "analysis_id": analysis.id if analysis else None,
            "jd_id": analysis.jd_id if analysis else None
        })
    return results

# ================= SKILL GAPS & RECOMMENDATIONS ENDPOINTS =================

@app.get("/api/skills/gap-list")
def get_gaps(analysisId: Optional[str] = None, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not analysisId:
        # Get latest analysis overall
        latest_resume = db.query(Resume).filter(Resume.user_id == user.id).order_by(Resume.version_number.desc()).first()
        if not latest_resume:
            return []
        latest_analysis = db.query(AtsAnalysis).filter(AtsAnalysis.resume_id == latest_resume.id).order_by(AtsAnalysis.created_at.desc()).first()
        if not latest_analysis:
            return []
        analysisId = latest_analysis.id
        
    gaps = db.query(SkillGap).filter(SkillGap.ats_analysis_id == analysisId).all()
    results = []
    for g in gaps:
        roadmap = {}
        try:
            if g.learning_roadmap and g.learning_roadmap != "{}":
                roadmap = json.loads(g.learning_roadmap)
        except Exception:
            pass
            
        results.append({
            "id": g.id,
            "skill_name": g.skill_name,
            "description": g.gap_description,
            "importance": g.importance_level,
            "prerequisites": g.pre_requisites.split(",") if g.pre_requisites else [],
            "weeks_needed": g.estimated_weeks,
            "roadmap": roadmap
        })
    return results

@app.post("/api/skills/roadmap")
def create_roadmap(skill_gap_id: str = Form(...), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    gap = db.query(SkillGap).filter(SkillGap.id == skill_gap_id).first()
    if not gap:
        raise HTTPException(status_code=404, detail="Skill gap not found.")
        
    # Trigger Career Coach Agent (Agent 1) to generate roadmap
    agent = CoachAgent()
    roadmap_data = agent.generate_roadmap(gap.skill_name, gap.pre_requisites.split(",") if gap.pre_requisites else [])
    
    gap.learning_roadmap = json.dumps(roadmap_data)
    db.commit()
    
    # Store recommended resources
    for resource in roadmap_data.get("resources", []):
        rec = LearningRecommendation(
            user_id=user.id,
            skill_gap_id=gap.id,
            title=resource.get("title", f"Learn {gap.skill_name}"),
            type=resource.get("type", "documentation"),
            resource_url=resource.get("url", "#"),
            provider=resource.get("provider", "Web"),
            cost=resource.get("cost", "Free"),
            status="not_started"
        )
        db.add(rec)
        db.commit()
        
    return roadmap_data

@app.get("/api/recommendations/resources")
def get_recommendations(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    recs = db.query(LearningRecommendation).filter(LearningRecommendation.user_id == user.id).all()
    return [{
        "id": r.id,
        "title": r.title,
        "type": r.type,
        "url": r.resource_url,
        "provider": r.provider,
        "cost": r.cost,
        "status": r.status,
        "skill_gap_id": r.skill_gap_id
    } for r in recs]

@app.put("/api/recommendations/update-status")
def update_rec_status(
    recommendation_id: str = Form(...),
    status: str = Form(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    rec = db.query(LearningRecommendation).filter(
        LearningRecommendation.id == recommendation_id,
        LearningRecommendation.user_id == user.id
    ).first()
    if not rec:
        raise HTTPException(status_code=404, detail="Recommendation not found.")
        
    rec.status = status
    db.commit()
    return {"status": "success", "message": "Recommendation progress updated."}

# ================= CAREER GROWTH SIMULATION ENDPOINTS =================

@app.post("/api/skills/simulate")
def simulate_skills(
    resume_id: str = Form(""),
    jd_id: str = Form(""),
    acquired_skills: str = Form(...), # Comma separated
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    # Auto-resolve resume if not provided or invalid
    resume = None
    if resume_id:
        resume = db.query(Resume).filter(Resume.id == resume_id, Resume.user_id == user.id).first()
    if not resume:
        resume = db.query(Resume).filter(Resume.user_id == user.id).order_by(Resume.version_number.desc()).first()
    if not resume:
        raise HTTPException(status_code=404, detail="No resume found. Please upload a resume first.")

    # Auto-resolve JD from latest analysis if not provided or invalid
    jd = None
    if jd_id:
        jd = db.query(JobDescription).filter(JobDescription.id == jd_id, JobDescription.user_id == user.id).first()
    
    # Find the latest analysis for this resume
    latest_analysis = None
    if jd:
        latest_analysis = db.query(AtsAnalysis).filter(AtsAnalysis.resume_id == resume.id, AtsAnalysis.jd_id == jd.id).order_by(AtsAnalysis.created_at.desc()).first()
    if not latest_analysis:
        latest_analysis = db.query(AtsAnalysis).filter(AtsAnalysis.resume_id == resume.id).order_by(AtsAnalysis.created_at.desc()).first()
    if not latest_analysis:
        # No analysis yet — use a baseline score
        latest_analysis_score = 55
    else:
        latest_analysis_score = latest_analysis.ats_score
    
    original_score = latest_analysis_score
    
    # Calculate virtual improvement score
    skills_list = [s.strip().lower() for s in acquired_skills.split(",") if s.strip()]
    score_boost = len(skills_list) * 7 # Boost score by 7 points per skill toggled
    simulated_score = min(98, original_score + score_boost)
    
    return {
        "original_score": original_score,
        "simulated_score": simulated_score,
        "delta": simulated_score - original_score
    }

# ================= INTERACTIVE MOCK INTERVIEW ENDPOINTS =================

@app.post("/api/mock-interview/start")
def start_interview(
    resume_id: str = Form(...),
    jd_id: str = Form(""),
    type: str = Form("hybrid"), # technical, behavioral
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    check_quota(user, db)
    
    resume = db.query(Resume).filter(Resume.id == resume_id, Resume.user_id == user.id).first()
    if not resume:
        raise HTTPException(status_code=400, detail="Cannot initialize interview: resume not found.")
    
    # Auto-resolve JD: try supplied ID first, then fall back to latest analysis JD
    jd = None
    if jd_id:
        jd = db.query(JobDescription).filter(JobDescription.id == jd_id, JobDescription.user_id == user.id).first()
    if not jd:
        # Try to find JD from user's latest analysis
        latest_analysis = db.query(AtsAnalysis).filter(AtsAnalysis.resume_id == resume.id).order_by(AtsAnalysis.created_at.desc()).first()
        if latest_analysis:
            jd = db.query(JobDescription).filter(JobDescription.id == latest_analysis.jd_id).first()
    if not jd:
        # Still no JD — look for any JD the user has ever submitted
        jd = db.query(JobDescription).filter(JobDescription.user_id == user.id).order_by(JobDescription.created_at.desc()).first()
    
    # Build JD text for the agent (allow generic interview if no JD at all)
    jd_text = jd.raw_text if jd else "General software engineering role requiring problem-solving, data structures, and system design skills."
    jd_id_resolved = jd.id if jd else None
        
    interview = MockInterview(
        user_id=user.id,
        resume_id=resume.id,
        jd_id=jd_id_resolved,
        type=type
    )
    db.add(interview)
    db.commit()
    db.refresh(interview)
    
    # Trigger Interviewer Agent (Agent 3) to ask the first question
    agent = InterviewerAgent()
    first_question = agent.generate_next_question([], resume.raw_text, jd_text, type)
    if not first_question.strip():
        first_question = "Welcome to your mock interview! Let's start with a basic question. Can you walk me through your technical background and experience?"
        
    # Save interviewer's question
    msg = InterviewMessage(
        mock_interview_id=interview.id,
        sender="assistant",
        message_text=first_question
    )
    db.add(msg)
    db.commit()
    
    return {
        "interview_id": interview.id,
        "question": first_question
    }

@app.post("/api/mock-interview/submit-turn")
def submit_turn(
    interview_id: str = Form(...),
    answer_text: str = Form(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    # Enforce daily quota check on execution
    check_quota(user, db, increment=True)
    
    interview = db.query(MockInterview).filter(MockInterview.id == interview_id, MockInterview.user_id == user.id).first()
    if not interview:
        raise HTTPException(status_code=404, detail="Interview session not found.")
        
    resume = db.query(Resume).filter(Resume.id == interview.resume_id).first()
    jd = db.query(JobDescription).filter(JobDescription.id == interview.jd_id).first()
    
    # Save candidate answer
    user_msg = InterviewMessage(
        mock_interview_id=interview.id,
        sender="user",
        message_text=answer_text
    )
    db.add(user_msg)
    db.commit()
    
    # Retrieve last asked question
    last_assistant_msg = db.query(InterviewMessage).filter(
        InterviewMessage.mock_interview_id == interview.id,
        InterviewMessage.sender == "assistant"
    ).order_by(InterviewMessage.created_at.desc()).first()
    
    last_question = last_assistant_msg.message_text if last_assistant_msg else "Describe your background."
    
    # Evaluate last turn
    agent = InterviewerAgent()
    eval_result = agent.evaluate_response(last_question, answer_text)
    user_msg.feedback = json.dumps(eval_result)
    db.commit()
    
    # Count user messages to see if we reached 5 turns limit
    turn_count = db.query(InterviewMessage).filter(
        InterviewMessage.mock_interview_id == interview.id,
        InterviewMessage.sender == "user"
    ).count()
    
    if turn_count >= 5:
        # Wrap up interview
        all_user_messages = db.query(InterviewMessage).filter(
            InterviewMessage.mock_interview_id == interview.id,
            InterviewMessage.sender == "user"
        ).all()
        
        scores = []
        for m in all_user_messages:
            try:
                f_data = json.loads(m.feedback)
                scores.append(f_data.get("correctness_score", 70))
            except Exception:
                pass
        avg_score = int(sum(scores) / len(scores)) if scores else 70
        
        interview.overall_score = avg_score
        interview.feedback_summary = f"Mock Interview finished. You scored {avg_score}/100. Check individual answers feedback below."
        interview.completed_at = datetime.datetime.utcnow()
        db.commit()
        
        return {
            "finished": True,
            "overall_score": avg_score,
            "feedback_summary": interview.feedback_summary
        }
        
    # Generate next question
    all_msgs = db.query(InterviewMessage).filter(InterviewMessage.mock_interview_id == interview.id).order_by(InterviewMessage.created_at.asc()).all()
    history = [{"sender": m.sender, "message_text": m.message_text} for m in all_msgs]
    
    next_question = agent.generate_next_question(history, resume.raw_text if resume else "", jd.raw_text if jd else "", interview.type)
    if not next_question.strip():
        next_question = "What is the biggest technical challenge you've faced, and how did you resolve it?"
        
    # Save next question
    assistant_msg = InterviewMessage(
        mock_interview_id=interview.id,
        sender="assistant",
        message_text=next_question
    )
    db.add(assistant_msg)
    db.commit()
    
    return {
        "finished": False,
        "question": next_question,
        "feedback": eval_result
    }

@app.get("/api/mock-interview/results")
def get_interview_results(interviewId: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    interview = db.query(MockInterview).filter(MockInterview.id == interviewId, MockInterview.user_id == user.id).first()
    if not interview:
        raise HTTPException(status_code=404, detail="Interview not found.")
        
    messages = db.query(InterviewMessage).filter(InterviewMessage.mock_interview_id == interview.id).order_by(InterviewMessage.created_at.asc()).all()
    formatted_messages = []
    for m in messages:
        feedback_parsed = {}
        try:
            if m.feedback and m.feedback != "{}":
                feedback_parsed = json.loads(m.feedback)
        except Exception:
            pass
        formatted_messages.append({
            "sender": m.sender,
            "message_text": m.message_text,
            "feedback": feedback_parsed
        })
        
    return {
        "id": interview.id,
        "type": interview.type,
        "overall_score": interview.overall_score,
        "feedback_summary": interview.feedback_summary,
        "completed_at": interview.completed_at.isoformat() if interview.completed_at else None,
        "messages": formatted_messages
    }

# ================= FLOATING AI CAREER COACH ASSISTANT ENDPOINTS =================

@app.post("/api/agent-chat/coach")
def chat_coach(
    message: str = Form(...),
    chat_id: Optional[str] = Form(None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    check_quota(user, db)
    
    if not chat_id:
        chat = CareerCoachChat(user_id=user.id, title=f"Coach Session - {datetime.date.today()}")
        db.add(chat)
        db.commit()
        db.refresh(chat)
        chat_id = chat.id
    else:
        chat = db.query(CareerCoachChat).filter(CareerCoachChat.id == chat_id, CareerCoachChat.user_id == user.id).first()
        if not chat:
            raise HTTPException(status_code=404, detail="Chat not found.")
            
    # Save user message
    user_msg = CareerCoachMessage(
        chat_id=chat_id,
        sender="user",
        message_text=message
    )
    db.add(user_msg)
    db.commit()
    
    # Retrieve context
    all_msgs = db.query(CareerCoachMessage).filter(CareerCoachMessage.chat_id == chat_id).order_by(CareerCoachMessage.created_at.asc()).all()
    history = [{"sender": m.sender, "message_text": m.message_text} for m in all_msgs]
    
    # Get user profile information to augment prompt
    profile = db.query(UserProfile).filter(UserProfile.user_id == user.id).first()
    target_role = profile.target_role if profile else "Developer"
    
    latest_resume = db.query(Resume).filter(Resume.user_id == user.id).order_by(Resume.version_number.desc()).first()
    missing_skills = []
    if latest_resume:
        latest_analysis = db.query(AtsAnalysis).filter(AtsAnalysis.resume_id == latest_resume.id).order_by(AtsAnalysis.created_at.desc()).first()
        if latest_analysis:
            gaps = db.query(SkillGap).filter(SkillGap.ats_analysis_id == latest_analysis.id).all()
            missing_skills = [g.skill_name for g in gaps]
            
    # Trigger Coach Agent (Agent 1)
    agent = CoachAgent()
    coach_result = agent.chat_with_coach(history[:-1], message, target_role, missing_skills)
    
    # Save assistant message
    asst_msg = CareerCoachMessage(
        chat_id=chat_id,
        sender="assistant",
        message_text=coach_result.get("response_text", "I'm processing your details."),
        suggested_skills=",".join(coach_result.get("suggested_skills", [])),
        learning_plan_update=json.dumps(coach_result.get("learning_plan_update", {}))
    )
    db.add(asst_msg)
    db.commit()
    
    # If the coach updated the learning plan with actionable steps, add a learning recommendation
    plan = coach_result.get("learning_plan_update", {})
    if plan and plan.get("title") and plan.get("title") != "None":
        rec = LearningRecommendation(
            user_id=user.id,
            title=plan.get("title"),
            type="project",
            resource_url="#",
            provider="AI Coach suggestion",
            description=plan.get("description"),
            cost="Free",
            status="not_started"
        )
        db.add(rec)
        db.commit()
        
    return {
        "chat_id": chat_id,
        "response": asst_msg.message_text,
        "suggested_skills": coach_result.get("suggested_skills", []),
        "learning_plan": plan
    }

@app.get("/api/agent-chat/coach/chats")
def get_coach_chats(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    chats = db.query(CareerCoachChat).filter(CareerCoachChat.user_id == user.id).order_by(CareerCoachChat.updated_at.desc()).all()
    return [{"id": c.id, "title": c.title, "created_at": c.created_at.isoformat()} for c in chats]

@app.get("/api/agent-chat/coach/history")
def get_chat_history(chatId: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    chat = db.query(CareerCoachChat).filter(CareerCoachChat.id == chatId, CareerCoachChat.user_id == user.id).first()
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found.")
        
    msgs = db.query(CareerCoachMessage).filter(CareerCoachMessage.chat_id == chatId).order_by(CareerCoachMessage.created_at.asc()).all()
    return [{
        "sender": m.sender,
        "message_text": m.message_text,
        "suggested_skills": m.suggested_skills.split(",") if m.suggested_skills else [],
        "created_at": m.created_at.isoformat()
    } for m in msgs]

# ================= SUBSCRIPTIONS & MOCK BILLING ENDPOINTS =================

@app.get("/api/subscription/usage")
def get_subscription_usage(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    quota_info = check_quota(user, db)
    return {
        "is_subscribed": quota_info["subscribed"],
        "tier": quota_info.get("tier"),
        "trials_used": quota_info["trials_used"],
        "max_free_trials": quota_info["limit"]
    }

@app.post("/api/subscription/checkout")
def mock_checkout(
    tier: str = Form(...), # daily, monthly, yearly
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if tier not in ["daily", "monthly", "yearly"]:
        raise HTTPException(status_code=400, detail="Invalid subscription tier chosen.")
        
    # Simulate a successful checkout session and write active subscription record
    now = datetime.datetime.utcnow()
    if tier == "daily":
        end_period = now + datetime.timedelta(days=1)
    elif tier == "monthly":
        end_period = now + datetime.timedelta(days=30)
    else:
        end_period = now + datetime.timedelta(days=365)
        
    sub = Subscription(
        user_id=user.id,
        tier=tier,
        status="active",
        stripe_sub_id=f"sub_mock_{str(uuid.uuid4())[:8]}",
        current_period_start=now,
        current_period_end=end_period
    )
    db.add(sub)
    db.commit()
    
    return {
        "status": "success",
        "message": f"Successfully purchased {tier} pass/subscription!",
        "expires_at": end_period.isoformat()
    }

# ================= ADMIN CONTROLS ENDPOINTS =================

@app.get("/api/admin/settings")
def get_admin_settings(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Forbidden. Admin privileges required.")
    settings = db.query(SystemSettings).all()
    return {s.id: s.val for s in settings}

@app.post("/api/admin/settings")
def save_admin_settings(
    settings_json: str = Form(...),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Forbidden. Admin privileges required.")
    try:
        data = json.loads(settings_json)
        for key, val in data.items():
            setting = db.query(SystemSettings).filter(SystemSettings.id == key).first()
            if not setting:
                setting = SystemSettings(id=key, val=str(val))
                db.add(setting)
            else:
                setting.val = str(val)
            db.commit()
        return {"status": "success", "message": "Settings updated successfully."}
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid payload: {e}")

# ================= REDIRECTS AND STATIC SERVING =================

# Mount static folder
app.mount("/static", StaticFiles(directory="static"), name="static")

@app.get("/")
def index():
    return RedirectResponse(url="/static/index.html")

if __name__ == "__main__":
    import uvicorn
    # Run server locally on standard port 8000
    uvicorn.run(app, host="127.0.0.1", port=8000)
