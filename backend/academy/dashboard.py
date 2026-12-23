"""Small, read-optimized projections shared by the six screens."""
from datetime import datetime,timezone,timedelta
import json
from sqlalchemy import text
from . import content,data,sales,assessment,tutor,access
from .db import rows,row
from .settings import ROOT
from .fixtures import TOPICS,offers,YEAR
from .gateway import report_budget


def jobs(c,user,limit=12):
    return rows(c,"""SELECT j.id,j.module,j.kind,j.actor,j.state,j.attempt,j.created_at,j.updated_at,
        j.error,j.lane,j.revision,k.step FROM job j LEFT JOIN LATERAL (
        SELECT step FROM job_event WHERE job_id=j.id ORDER BY seq DESC LIMIT 1
        ) k ON true WHERE (:admin OR j.actor=:actor) ORDER BY created_at DESC LIMIT :n""",
        admin=user.duty=="admin",actor=user.id,n=limit)


def session(c,user):
    return dict(user=user,modules=rows(c,"SELECT * FROM module WHERE slug=ANY(:m) ORDER BY ordinal",
                m=list(access.ACCESS[user.duty])),topics=TOPICS,accounts=rows(c,"""SELECT id,display_name AS name,duty
                FROM account WHERE active ORDER BY CASE WHEN id='demo' THEN 0 ELSE 1 END,duty,id"""),
                year=YEAR,jobs=jobs(c,user,6))


def productions(c,user):
    projects=rows(c,"""SELECT p.id,p.topic,p.headline,p.audience,p.aim,p.created_at,p.evidence,
         j.id AS job,j.state,j.error,j.actor FROM project p LEFT JOIN job j ON j.input->>'project'=p.id::text
         AND j.kind='production' ORDER BY p.created_at DESC LIMIT 35""")
    works=rows(c,"""SELECT w.*,e.title,e.digest,a.detail->>'engine' AS engine FROM work w
        LEFT JOIN edition e ON e.work_id=w.id AND e.revision=w.revision
        LEFT JOIN LATERAL (SELECT detail FROM audit WHERE entity=w.id::text AND action IN ('work.created','work.edit')
            ORDER BY seq DESC LIMIT 1) a ON true
        WHERE w.project_id=ANY(CAST(:p AS uuid[])) ORDER BY w.channel""",p=[str(i["id"]) for i in projects])
    traffic=data.performance(c)
    by_id={r["id"]:r for r in traffic}
    for work in works:work["traffic"]=by_id.get(work["id"])
    for p in projects:
        p["works"]=sorted([w for w in works if w["project_id"]==p["id"]],key=lambda w:list(content.CHANNELS).index(w["channel"]))
    handouts=rows(c,"""SELECT id,topic,name,location,revision FROM source s
        WHERE kind='note' AND active AND 'content'=ANY(permitted) AND cohort=:year AND course='858'
        AND attributes->>'imported'='true' AND topic=ANY(:topics)
        AND EXISTS (SELECT 1 FROM chunk WHERE source_id=s.id AND embedding IS NOT NULL)
        ORDER BY name,revision DESC,id""",year=YEAR,topics=list(TOPICS))
    return dict(topics=content.options(c,traffic),projects=projects,channels=content.CHANNELS,handouts=handouts)


def admissions(c,user):
    threads=rows(c,"""SELECT t.id,t.person,t.latest,t.opened_at,t.channel,t.facts,i.content AS preview,
                 i.at AS last_at,coalesce(r.through,0) AS answered,b.confirmed_at
           FROM thread t LEFT JOIN inbound i ON i.thread_id=t.id AND i.seq=t.latest
           LEFT JOIN LATERAL (SELECT through FROM outbound WHERE thread_id=t.id ORDER BY through DESC LIMIT 1) r ON true
           LEFT JOIN booking b ON b.thread_id=t.id AND b.cohort=t.cohort
           ORDER BY coalesce(i.at,t.opened_at) DESC,t.person DESC LIMIT 100""")
    works=rows(c,"""SELECT w.id,w.channel,w.published_revision,e.title FROM work w
         JOIN edition e ON e.work_id=w.id AND e.revision=w.published_revision
         JOIN source s ON s.code='work-'||w.id::text AND s.active
         WHERE 'admissions'=ANY(s.permitted) ORDER BY w.published_at DESC""")
    return dict(threads=threads,works=works,offers=offers(c),channels=content.CHANNELS)


def centre(c,user):
    sources=rows(c,"""SELECT s.id,s.code,s.kind,s.topic,s.name,s.location,s.revision,s.cohort,s.media,
        s.attributes->>'range' AS scope,s.attributes->>'year' AS year,
        count(k.id) AS chunks,count(k.embedding) AS indexed
        FROM source s LEFT JOIN chunk k ON k.source_id=s.id WHERE s.active AND 'data'=ANY(s.permitted)
        GROUP BY s.id ORDER BY s.created_at DESC,s.code""")
    summary=rows(c,"SELECT left(batch,12) AS batch,source_version,received AS received_at,summary FROM intake ORDER BY received DESC LIMIT 12")
    candidates=rows(c,"""SELECT id,person,concern,stage,dialogue,strategy,assets,outcome FROM conversation_case
         ORDER BY concern,stage,id LIMIT 40""")
    families=rows(c,"""SELECT topic,kind,count(*) AS questions,count(DISTINCT family) families
                         FROM question WHERE active GROUP BY topic,kind ORDER BY topic,kind""")
    reports=rows(c,"""SELECT id,cutoff,left(digest,12) AS digest,data->'counts' AS counts,data->'assigned' AS assigned
                 FROM report WHERE kind='learning' ORDER BY cutoff DESC LIMIT 8""")
    now=datetime.now(timezone.utc)
    latest=row(c,"SELECT max(opened_at) AS first FROM thread")["first"] or now
    return dict(sources=sources,offers=offers(c),intakes=summary,cases=candidates,groups=data.group_stats(c),
            performance=data.performance(c),acquisition=data.acquisition(c),channels=content.CHANNELS,
            simulated=data.conversions(c,max(now,latest+timedelta(days=14))),
            feedback=data.material_feedback(c),roster=data.reconciliation(c),reports=reports,
            conversions=data.conversions(c,now),families=families,
            recent=rows(c,"""SELECT b.id,b.group_code,b.cohort,t.person,t.channel,b.confirmed_at,
              coalesce(sum(CASE WHEN p.refund_of IS NULL THEN p.cents ELSE -p.cents END),0) AS net
              FROM booking b JOIN thread t ON t.id=b.thread_id LEFT JOIN payment p ON p.booking_id=b.id
              GROUP BY b.id,t.id ORDER BY b.confirmed_at DESC LIMIT 20"""))


def platform(c,user):
    totals=row(c,"""WITH latest AS (
        SELECT DISTINCT ON (entity) entity,detail->>'status' AS state FROM audit
        WHERE action IN ('tool.begin','tool.end') ORDER BY entity,seq DESC
      ) SELECT count(*) AS total,count(*) FILTER (WHERE state='completed') AS completed,
        count(*) FILTER (WHERE state='failed') AS failed,
        count(*) FILTER (WHERE state IN ('pending','unknown')) AS pending FROM latest""")
    tools=rows(c,"""SELECT * FROM (
        SELECT DISTINCT ON (entity) entity AS id,module,at,trace,detail->>'name' AS tool,
              detail->>'status' AS state,detail->'count' AS count,detail->'duration_ms' AS duration_ms
        FROM audit WHERE action IN ('tool.begin','tool.end') ORDER BY entity,seq DESC
    ) receipt ORDER BY at DESC LIMIT 60""")
    counters=rows(c,"""SELECT module,model,count(*) calls,coalesce(sum(tokens_in),0) AS input,
        coalesce(sum(tokens_out),0) AS output,coalesce(sum(cost_micro_yuan),0) AS cost,
        count(*) FILTER(WHERE state='completed') AS completed,
        round(avg(duration_ms)) AS avg_ms FROM call_receipt GROUP BY module,model ORDER BY module,model""")
    logs=rows(c,"""SELECT id,module,model,operation,prompt_version,state,started_at,duration_ms,
          tokens_in,tokens_out,cost_micro_yuan,output->'events' AS events
          FROM call_receipt ORDER BY started_at DESC LIMIT 40""")
    scores=rows(c,"""SELECT DISTINCT ON(code) code,variant,input_version,results,recorded_at
                       FROM experiment ORDER BY code,recorded_at DESC""")
    training=ROOT/"docs/evidence/lora-initial.json"
    lora=json.loads(training.read_text(encoding="utf8")) if training.is_file() else None
    return dict(usage=counters,calls=logs,tools=tools,tool_counts=totals,jobs=jobs(c,user,30),tests=scores,training=lora,
        budget=report_budget(),sources=row(c,"""SELECT count(*) AS total,count(embedding) AS vectors
          FROM chunk k JOIN source s ON k.source_id=s.id WHERE s.active AND 'platform'=ANY(s.permitted)"""),
        actions=rows(c,"""SELECT at,module,action,entity,trace FROM audit
             WHERE action NOT IN ('login','job.submit') ORDER BY seq DESC LIMIT 35"""))


def gradebook(c,user):
    who=user.id if user.duty=="student" else None
    papers=rows(c,"""SELECT p.id,p.name,p.created_at,p.formal,p.blueprint,p.version,
             CASE WHEN CAST(:who AS text) IS NULL THEN p.roster ELSE ARRAY[CAST(:who AS text)] END roster
            FROM paper p WHERE CAST(:who AS text) IS NULL OR :who=ANY(p.roster)
            ORDER BY p.created_at DESC LIMIT 60""",who=who)
    grades=rows(c,"""SELECT s.id,s.paper_id,s.person,s.round,s.state,s.version,s.created_at,
        CASE WHEN CAST(:who AS text) IS NULL OR g.final THEN g.points END AS points,g.final
        FROM submission s LEFT JOIN grade g ON g.submission_id=s.id AND g.version=s.version
        WHERE (CAST(:who AS text) IS NULL OR s.person=:who) AND s.paper_id=ANY(CAST(:papers AS uuid[]))
        ORDER BY s.created_at DESC""",who=who,papers=[str(p["id"]) for p in papers])
    for p in papers:p["submissions"]=[g for g in grades if g["paper_id"]==p["id"]]
    return dict(papers=papers,learning=data.learning(c,who),pool=row(c,"""SELECT count(*) AS n,count(DISTINCT family) AS families
        FROM question WHERE active"""),roster=rows(c,"""SELECT r.person,coalesce(a.display_name,r.person) AS name
         FROM roster r LEFT JOIN account a ON a.id=r.person WHERE r.active AND r.cohort=:y
         AND (CAST(:who AS text) IS NULL OR r.person=:who) ORDER BY r.person""",y=YEAR,who=who))


def plans(c,user):
    who=user.id if user.duty=="student" else None
    items=rows(c,"""SELECT i.id,i.person,i.version,i.state,i.created_at,i.submission_id,i.mistake,
         i.diagnosis->>'first' AS step,q.topic,p.name,i.question_id,s.paper_id,
         coalesce(a.display_name,s.person) AS learner, count(t.seq) AS turns,max(t.hint) AS hints
         FROM practice i JOIN question q ON q.id=i.question_id JOIN submission s ON i.submission_id=s.id
         JOIN paper p ON s.paper_id=p.id LEFT JOIN attempt t ON t.practice_id=i.id LEFT JOIN account a ON s.person=a.id
         WHERE CAST(:who AS text) IS NULL OR i.person=:who
         GROUP BY i.id,q.topic,s.id,p.name,a.display_name
         ORDER BY i.created_at DESC LIMIT 100""",who=who)
    return dict(plans=items,learning=data.learning(c,who))


READ={"content":productions,"admissions":admissions,"data":centre,"platform":platform,
      "assessment":gradebook,"tutor":plans}
