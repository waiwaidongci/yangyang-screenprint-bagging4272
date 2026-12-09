from uuid import uuid4

from psycopg.types.json import Jsonb


def insert(conn, base_run_id, base_dataset_id, supplement_dataset_id, candidate_run_id,
           actor_id, request_key, content_key, returns, report):
    supplement_id = uuid4()
    conn.execute(
        """INSERT INTO supplements(id,base_run_id,base_dataset_id,supplement_dataset_id,candidate_run_id,
        submitted_by,request_key,content_key,returns,report) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (supplement_id, base_run_id, base_dataset_id, supplement_dataset_id, candidate_run_id,
         actor_id, request_key, content_key, Jsonb(returns), Jsonb(report)),
    )
    return retrieve(conn, supplement_id)


def retrieve(conn, supplement_id):
    return conn.execute("SELECT * FROM supplements WHERE id=%s", (supplement_id,)).fetchone()


def find_content(conn, base_run_id, content_key):
    return conn.execute(
        "SELECT * FROM supplements WHERE base_run_id=%s AND content_key=%s",
        (base_run_id, content_key),
    ).fetchone()


def by_request_key(conn, actor_id, request_key):
    return conn.execute(
        "SELECT * FROM supplements WHERE submitted_by=%s AND request_key=%s",
        (actor_id, request_key),
    ).fetchone()


def active_for_base(conn, base_run_id):
    """An in-flight supplement: its candidate has no final review and did not fail."""
    return conn.execute(
        """SELECT s.*, r.state AS candidate_state, v.verdict AS candidate_verdict
        FROM supplements s
        JOIN runs r ON r.id=s.candidate_run_id
        LEFT JOIN reviews v ON v.run_id=s.candidate_run_id
        WHERE s.base_run_id=%s
          AND v.verdict IS NULL
          AND r.state <> 'failed'
        ORDER BY s.created_at DESC, s.id DESC LIMIT 1""",
        (base_run_id,),
    ).fetchone()


def find_candidate(conn, candidate_run_id):
    return conn.execute(
        "SELECT * FROM supplements WHERE candidate_run_id=%s", (candidate_run_id,),
    ).fetchone()


def approved_for_base(conn, base_run_id):
    """A supplement of this base whose candidate was already approved and published."""
    return conn.execute(
        """SELECT s.* FROM supplements s
        JOIN reviews v ON v.run_id=s.candidate_run_id AND v.verdict='approve'
        WHERE s.base_run_id=%s
        ORDER BY s.created_at DESC, s.id DESC LIMIT 1""",
        (base_run_id,),
    ).fetchone()


def latest_for_base(conn, base_run_id):
    return conn.execute(
        "SELECT * FROM supplements WHERE base_run_id=%s ORDER BY created_at DESC, id DESC",
        (base_run_id,),
    ).fetchall()
