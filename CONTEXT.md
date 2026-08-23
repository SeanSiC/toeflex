# TOEFLex Domain Language

TOEFLex turns authorized TOEFL sample material into governed assessment content and uses learner performance to organize repeated practice across training institutions. This glossary defines the canonical business language used by product, design, and implementation work.

## Organizations and people

**Institution**:
A training organization whose private content, memberships, and learner records form an isolated ownership scope.
_Avoid_: Tenant, customer account, school account

**User**:
A person with one platform identity who may participate in one or more institutions.
_Avoid_: Account, login

**Membership**:
The relationship that gives a User one or more roles within an Institution.
_Avoid_: Institution user, tenant user

**Platform Administrator**:
A User who manages Institutions, platform policy, and operational access without gaining content-publication authority from that role alone.
_Avoid_: Superuser, Platform Reviewer

**Platform Reviewer**:
A User authorized to publish Public Content and approve promotion of Private Content.
_Avoid_: Global editor, super reviewer

**Institution Administrator**:
A User authorized to manage Memberships and role assignments for one Institution.
_Avoid_: Tenant administrator, customer administrator

**Institution Content Editor**:
A User authorized by an Institution to submit source material and prepare content for review.
_Avoid_: Uploader, Institution Reviewer

**Institution Reviewer**:
A User authorized by an Institution to publish that Institution's Private Content.
_Avoid_: Tenant reviewer, local approver

**Instructor**:
A User who guides Learners and interprets their progress within an Institution.
_Avoid_: Coach, teacher account

**Learner**:
A User who completes Learning Sessions and receives evaluations and review work.
_Avoid_: Candidate, student account, examinee

## Source and assessment content

**Source Package**:
A submitted collection of related source material intended to produce assessment content.
_Avoid_: Upload, folder, batch

**Source Asset**:
An immutable original document, image, audio file, video file, or archive belonging to a Source Package.
_Avoid_: File, attachment

**Exam Occurrence**:
An independently identified examination set or sitting represented by source material.
_Avoid_: Folder date, file version

**Source Evidence**:
The exact source location supporting a structured value, such as a page region or media time range.
_Avoid_: Citation, source note

**Structured Draft**:
An unpublished interpretation of source material that remains subject to validation and review.
_Avoid_: Extracted question, parsed result

**Assessment Item**:
The canonical unit that presents stimuli, requests a response, and declares how the response is evaluated.
_Avoid_: Question as a universal term, exercise, problem

**Stimulus**:
Text, image, audio, or video material that an Assessment Item requires a Learner to perceive.
_Avoid_: Passage as a universal term, context, attachment

**Response Spec**:
The declared form and constraints of the response an Assessment Item accepts.
_Avoid_: Answer type, input format

**Scoring Spec**:
The validated answer key or formative rubric used to evaluate a response.
_Avoid_: Correct answer as a universal term, grading rule

**Learning Objective**:
A language capability, task capability, or test-taking strategy that learning activity is intended to develop or assess.
_Avoid_: Knowledge point as a universal term, tag, topic

**Question Occurrence**:
One observed appearance of an original assessment question within an Exam Occurrence.
_Avoid_: File match, duplicate

**Raw Duplicate Group**:
A set of Source Assets that represent the same underlying source material and therefore must not inflate occurrence frequency.
_Avoid_: Question cluster, repeated question

**Question Cluster**:
A versioned grouping of original Question Occurrences judged to be the same or substantially similar question.
_Avoid_: Duplicate group, question type, synthetic representative question

## Scope and publication

**Content Scope**:
The ownership and visibility domain under which content may be published and used.
_Avoid_: Namespace, access level

**Public Content**:
Platform-owned published content available to authorized Institutions.
_Avoid_: Shared private content, global copy

**Private Content**:
Published content owned by and visible only within one Institution.
_Avoid_: Local content, tenant content

**Promotion Candidate**:
A proposed platform-owned version derived from Private Content and awaiting Platform Reviewer approval.
_Avoid_: Shared item, public flag

**Content Version**:
An immutable revision of canonical or derived content with its own review and publication history.
_Avoid_: Edit, latest row

**Publication**:
The explicit reviewed act that makes a Content Version available to its authorized audience.
_Avoid_: Save, approve as an implicit side effect

## Corpus-derived scope

**Corpus Snapshot**:
A frozen, identifiable set of source material used for discovery, clustering, ranking, and coverage measurement.
_Avoid_: Current files, live corpus

**Cluster Frequency**:
The number of valid Question Occurrences assigned to a Question Cluster after raw source duplication is removed.
_Avoid_: File count, exam probability

**Coverage Policy**:
The rule that selects ranked Question Clusters until each examination section reaches its required cumulative coverage.
_Avoid_: Top questions, priority list

**Corpus-Derived Blueprint**:
A versioned product-scope definition produced from a Corpus Snapshot, reviewed Question Clusters, and a Coverage Policy.
_Avoid_: Official exam blueprint, exam forecast

**Coverage Report**:
The reproducible account of selected clusters, unresolved occurrences, planned coverage, and publication-ready coverage for each section.
_Avoid_: Ranking export, completion percentage

## Teaching and learning

**Explanation**:
Reviewed learning content that explains why an Assessment Item is answered or approached in a particular way.
_Avoid_: Answer key, solution as canonical source content

**Hint Sequence**:
An ordered set of reviewed prompts that progressively assists a Learner without changing the Assessment Item.
_Avoid_: Explanation, answer reveal

**Teaching Activity**:
Reviewed derived content that teaches or practises one or more Learning Objectives using an Assessment Item as evidence or context.
_Avoid_: Question, lesson as a universal term

**Learning Session Plan**:
A versioned selection and ordering of Assessment Items and teaching content for one Learner session.
_Avoid_: Playlist, generated quiz

**Learning Session**:
One delivered learning encounter created from a Learning Session Plan for a specific Learner.
_Avoid_: Quiz as a universal term, plan

**Attempt**:
An immutable record of a Learner's submitted response to a specific Assessment Item version.
_Avoid_: Answer, try

**Evaluation**:
A versioned judgment of an Attempt produced under a specific Scoring Spec.
_Avoid_: Score as a universal term, result

**Formative Evaluation**:
An Evaluation intended to guide learning without claiming an official or official-equivalent TOEFL score.
_Avoid_: Predicted TOEFL score, official grade

**Mastery Estimate**:
A derived statement of a Learner's current proficiency for a Learning Objective based on recorded evidence.
_Avoid_: Permanent skill level, score

**Review Plan**:
A learner-specific schedule of content to revisit based on Attempts, Evaluations, and Mastery Estimates.
_Avoid_: Copied wrong-question bank, favourites
