# Notes API Backend - Offline-First Sync Architecture

A Flask-based REST API for a notes application with offline-first synchronization capabilities, Firebase authentication, and AI-powered content enhancement.

## 🏗️ Architecture Overview

This backend implements an **offline-first synchronization system** designed for mobile applications that need to work seamlessly with or without internet connectivity. The architecture prioritizes conflict resolution, data consistency, and optimized Firebase operations.

### Key Features

- **Offline-First Sync**: Full and incremental synchronization support
- **Timestamp-Based Conflict Resolution**: Last-write-wins with client-server timestamp comparison
- **Firebase Integration**: Authentication via Firebase Auth, data storage in Firestore
- **AI Content Enhancement**: OpenAI GPT-3.5 integration for note improvement
- **Optimized Database Operations**: Minimal read/write operations through smart querying

## 📊 Database Schema

### Firestore Structure
```
users/
  {user_id}/                    # Firebase Auth UID
    notes/                      # Subcollection
      {uuid}/                   # Client-generated UUID
        uuid: "same-as-doc-id"  # Redundant for client convenience
        title: "Note title"
        content: "Note content"
        createdAt: "2025-01-01T12:00:00Z"    # Client creation time
        updatedAt: "2025-01-01T12:00:00Z"    # Client modification time
        syncedAt: "2025-01-01T12:00:00Z"     # Server sync timestamp
        isDeleted: false                      # Soft delete flag
```

### Field Explanations

- **`uuid`**: Client-generated uuid (stored both as document ID and field)
- **`createdAt`**: When the note was originally created (client timestamp)
- **`updatedAt`**: When the note was last modified by the user (client timestamp)
- **`syncedAt`**: When the note was last synchronized with the server (server timestamp)
- **`isDeleted`**: Soft delete flag for sync purposes (allows deletion tracking), only stored on firebase

## 🔄 Synchronization Logic

### The Three Timestamps System

The sync system uses three timestamps to handle offline scenarios and conflict resolution:

1. **`createdAt`**: Immutable creation timestamp
2. **`updatedAt`**: Client's last modification time
3. **`syncedAt`**: Server's last sync time

### Conflict Resolution Algorithm

```python
def should_update_note(client_updated_at, server_synced_at):
    # Only update if client's changes are newer than server's last sync
    return client_updated_at > server_synced_at
```

This **last-write-wins** strategy ensures:
- Client changes are only applied if they're newer than server state
- Prevents overwriting newer server data with stale client data
- Handles offline editing scenarios gracefully

## 🚀 Setup & Deployment

### Prerequisites
- Python 3.8+
- Firebase project with Firestore enabled
- OpenAI API key

### Installation
1. Clone the repository
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Configure environment variables:
   ```bash
   cp .env.example .env
   # Edit .env with your Firebase and OpenAI credentials
   ```
4. Run the server:
   ```bash
   python app.py
   ```

### Environment Configuration
```bash
# .env file
FIREBASE_SERVICE_ACCOUNT_PATH=firebase_adminsdk.json
OPENAI_API_KEY=your-openai-api-key-here
```

Server runs on `http://127.0.0.1:5001`

## 📡 API Endpoints

### Sync Modes

#### 1. Full Sync (Initial/Recovery)
```http
GET /notes
```
- Returns all non-deleted notes
- Used for initial app load or sync operations.

#### 2. Incremental Sync (Efficient Updates)
```http
GET /notes?lastSyncDate=2025-01-01T12:00:00Z
```
- Returns only notes modified since `lastSyncDate`
- Includes deleted notes (for deletion propagation)
- Dramatically reduces data transfer and Firebase read operations

### Authentication
All endpoints require Firebase ID token in Authorization header:
```
Authorization: Bearer <firebase-id-token>
```

### Core CRUD Operations

#### `GET /notes` - Retrieve Notes
**Query Parameters:**
- `lastSyncDate` (optional): ISO timestamp for incremental sync

**Response:**
```json
{
  "notes": [
    {
      "uuid": "client-generated-uuid",
      "title": "Note title",
      "content": "Note content", 
      "createdAt": "2025-01-01T12:00:00Z",
      "updatedAt": "2025-01-01T12:00:00Z",
      "isDeleted": false
    }
  ],
  "lastSyncDate": "2025-01-01T12:30:00Z"
}
```

**Behavior:**
- **Full sync(New client)**: Returns only `isDeleted: false` notes
- **Incremental sync**: Returns all notes where `syncedAt > lastSyncDate` (including deleted)
- Results sorted by `createdAt` (newest first)
- `syncedAt` field excluded from response

#### `POST /notes` - Create Note
**Purpose:** Creates new note using client-provided UUID as document ID

**Request Body:**
```json
{
  "uuid": "client-generated-uuid",
  "title": "Note title",
  "content": "Note content",
  "createdAt": "2025-01-01T12:00:00Z",
  "updatedAt": "2025-01-01T12:00:00Z"
}
```

**Required Fields:**
- `uuid` - Client-generated unique identifier
- `title` - Note title (cannot be empty)

**Optional Fields:**
- `content` - Note content
- `createdAt` - Creation timestamp (defaults to server time)
- `updatedAt` - Last update timestamp (defaults to server time)

**Response:** `201 Created`
```json
{
  "message": "Note created successfully"
}
```

**Behavior:**
- UUID collision extremely unlikely (client uses UUID package)
- Server adds `syncedAt` timestamp and `isDeleted: false`
- UUID stored both as document ID and inside document

#### `PUT /notes/{uuid}` - Update Note
**Purpose:** Updates existing note with conflict resolution based on timestamps

**Request Body:**
```json
{
  "title": "Updated title",
  "content": "Updated content",
  "updatedAt": "2025-01-01T12:00:00Z"
}
```

**Optional Fields:**
- `title` - Updated title (cannot be empty)
- `content` - Updated content
- `updatedAt` - Client's update timestamp


**Response:** `200 OK`
```json
{
  "message": "Note update processed successfully"
}
```

**Behavior:**
- **Conflict Resolution:** Only updates if `client.updatedAt > server.syncedAt`
- If client data is older, update is silently ignored (client gets latest state during sync)

#### `DELETE /notes/{uuid}` - Delete Note
**Purpose:** Soft delete note with conflict resolution based on timestamps

**Request Body (Optional):**
```json
{
  "updatedAt": "2025-01-01T12:00:00Z"
}
```

**Optional Fields:**
- `updatedAt` - Client's deletion timestamp

**Note:** Request body is entirely optional

**Response:** `200 OK`
```json
{
  "message": "Note deletion processed successfully"
}
```

**Behavior:**
- **Soft Delete:** Sets `isDeleted: true` instead of removing document
- **Conflict Resolution:** Only deletes if `client.updatedAt > server.syncedAt`
- If client data is older, deletion is silently ignored(so a month old operation from a desync device doesn't remove note)
- Always returns success (client gets latest state during sync)
- Can "re-delete" already deleted notes (updates timestamps)

#### `POST /notes/{uuid}/enhance` - AI Enhancement 
**Purpose:** Enhance note content using OpenAI GPT-3.5-turbo

**Request:** No request body needed

**Response:** `200 OK`
```json
{
  "uuid": "note-uuid",
  "title": "Original Title",
  "content": "Enhanced content with improved grammar and clarity...",
  "createdAt": "2025-01-01T10:00:00Z",
  "updatedAt": "2025-01-01T12:30:00Z"
}
```

**Behavior:**
- Uses **gpt-3.5-turbo** (fastest OpenAI model)
- Requires Firebase authentication
- Sends note content with prompt: Enhance this note content by fixing grammar, improving clarity, and making it more readable. Keep the same general length and meaning.
- Validates note exists and belongs to user
- Returns enhanced note in NoteModel format immediately
- Updates Firebase storage asynchronously for sync
- Works even if client times out (enhancement syncs later)

**Error Responses:**
- `401` - Missing/invalid Firebase token
- `404` - Note not found or doesn't belong to user
- `400` - Note content is empty
- `503` - OpenAI API not configured
- `500` - Enhancement failed

## 🔍 Query Optimization

### Firestore Query Patterns

The API is designed to minimize Firebase read/write operations:

#### Read Operations
- **Full sync**: Single collection query for user's notes
- **Incremental sync**: Filtered query using `syncedAt > lastSyncDate`
- **Individual operations**: Direct document reads using known UUIDs

#### Write Operations
- **Create**: Single document write (no existence check due to UUID uniqueness)
- **Update/Delete**: Conditional writes based on timestamp comparison
- **Conflict resolution**: Zero writes if client data is stale


## Security Model

### Authentication
- All endpoints require Firebase ID token in `Authorization: Bearer {token}` header
- Token verification extracts user ID for data isolation

### Data Isolation
- All notes stored in user-specific subcollections: `users/{user_id}/notes/`
- Server automatically filters data by authenticated user ID
- No cross-user data access possible

### Firestore Security Rules
```javascript
rules_version = '2';
service cloud.firestore {
  match /databases/{database}/documents {
    match /users/{userId}/notes/{noteId} {
      allow read, write: if request.auth != null && request.auth.uid == userId;
    }
  }
}
```

## 🔧 Error Handling

### HTTP Status Codes
- `200`: Success
- `201`: Created
- `400`: Bad request (validation errors)
- `401`: Unauthorized (invalid/missing Firebase token)
- `404`: Note not found
- `500`: Server error
- `503`: Service unavailable (OpenAI API not configured)
