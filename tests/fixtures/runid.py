"""One run id per pytest process: throw-away database and role names never collide."""
import uuid

RUN = uuid.uuid4().hex[:8]
