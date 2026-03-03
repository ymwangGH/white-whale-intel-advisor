from dataclasses import dataclass, field
from typing import List


@dataclass
class RawMessage:
    sender: str
    time: str
    content: str
    source_file: str


@dataclass
class AtomicClaim:
    claim_id: str
    topic: str
    claim_text: str
    entity: str
    location: str
    time_scope: str
    polarity: str
    source_type: str
    source_file: str
    evidence_from_chat: List[str] = field(default_factory=list)
    supporting_senders: List[str] = field(default_factory=list)


@dataclass
class OfficialEvidence:
    source_tier: str
    publisher: str
    title: str
    url: str
    published_at: str
    quote: str
    matched_reason: str = ""


@dataclass
class JudgedClaim:
    claim_id: str
    topic: str
    question: str
    judgement: str
    confidence: str
    claim_text: str
    why: str
    action_advice: str
    official_evidence: List[OfficialEvidence] = field(default_factory=list)
    community_evidence: List[str] = field(default_factory=list)
    conflict_notes: List[str] = field(default_factory=list)
