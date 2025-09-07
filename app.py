from flask import Flask, request, jsonify
from flask_cors import CORS
from functools import wraps
import firebase_admin
from firebase_admin import credentials, firestore, auth
from datetime import datetime
import os
from dotenv import load_dotenv
from dateutil import parser
import pytz
import openai

# Load environment variables
load_dotenv()

# Initialize Flask app
app = Flask(__name__)

# Enable CORS for all routes (allows Flutter app to connect)
CORS(app, resources={
    r"/*": {
        "origins": "*",  # Allow any origin during development
        "methods": ["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        "allow_headers": ["Content-Type", "Authorization"]
    }
})

# Initialize Firebase Admin SDK
def initialize_firebase():
    """Initialize Firebase Admin SDK with service account"""
    try:
        # Path to your Firebase service account JSON file
        service_account_path = os.getenv('FIREBASE_SERVICE_ACCOUNT_PATH')
        
        if not service_account_path or not os.path.exists(service_account_path):
            pass
            return None
            
        cred = credentials.Certificate(service_account_path)
        firebase_admin.initialize_app(cred)
        
        # Initialize Firestore client
        db = firestore.client()
        return db
    except Exception as e:
        pass
        return None

# Initialize Firestore database
db = initialize_firebase()

def verify_firebase_token(f):
    """Middleware decorator to verify Firebase ID token"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        # Get the Authorization header
        auth_header = request.headers.get('Authorization')
        
        if not auth_header:
            return jsonify({'error': 'Authorization header is missing'}), 401
            
        try:
            # Extract token from "Bearer <token>" format
            if not auth_header.startswith('Bearer '):
                return jsonify({'error': 'Invalid authorization header format'}), 401
                
            token = auth_header.split('Bearer ')[1]
            
            # Verify the Firebase ID token
            decoded_token = auth.verify_id_token(token)
            
            # Add user_id to request context for use in endpoints
            request.user_id = decoded_token['uid']
            
            return f(*args, **kwargs)
            
        except Exception as e:
            return jsonify({'error': 'Invalid or expired token'}), 401
            
    return decorated_function

# Helper functions for sync logic
def get_utc_timestamp():
    """Get current UTC timestamp in ISO format"""
    return datetime.utcnow().isoformat() + 'Z'

def parse_timestamp(timestamp_str):
    """Parse timestamp string to datetime object"""
    if not timestamp_str:
        return None
    try:
        return parser.parse(timestamp_str)
    except:
        return None

def should_update_note(client_updated_at, server_synced_at):
    """Check if client note should update server note based on timestamps"""
    if not client_updated_at or not server_synced_at:
        return True  # Update if missing timestamps
        
    client_dt = parse_timestamp(client_updated_at)
    server_dt = parse_timestamp(server_synced_at)
    
    if not client_dt or not server_dt:
        return True  # Update if can't parse timestamps
        
    # Make both timestamps timezone-naive for comparison
    if client_dt.tzinfo is not None:
        client_dt = client_dt.replace(tzinfo=None)
    if server_dt.tzinfo is not None:
        server_dt = server_dt.replace(tzinfo=None)
        
    # Update only if client's updatedAt > server's syncedAt
    return client_dt > server_dt

# Helper function to get note by UUID and verify ownership
def get_user_note(note_uuid, user_id, include_deleted=False):
    """Get a note by UUID from user's notes subcollection"""
    if not db:
        return None, {'error': 'Database not initialized'}, 500
        
    try:
        note_ref = db.collection('users').document(user_id).collection('notes').document(note_uuid)
        note = note_ref.get()
        
        if not note.exists:
            return None, {'error': 'Note not found'}, 404
            
        note_data = note.to_dict()
            
        # Check if note is deleted (unless we want deleted notes)
        if not include_deleted and note_data.get('isDeleted', False):
            return None, {'error': 'Note not found'}, 404
            
        # Add the document UUID to the data
        note_data['uuid'] = note_uuid
        
        return note_data, None, None
        
    except Exception as e:
        return None, {'error': 'Server error'}, 500

# API Routes

@app.route('/notes', methods=['GET'])
@verify_firebase_token
def get_notes():
    """Get notes for the authenticated user, with optional incremental sync"""
    if not db:
        return jsonify({'error': 'Database not initialized'}), 500
        
    try:
        # Get lastSyncDate parameter from client
        last_sync_date = request.args.get('lastSyncDate')
        
        # Query notes from user's subcollection
        notes_ref = db.collection('users').document(request.user_id).collection('notes')
        
        # Filter by syncedAt if lastSyncDate provided
        if last_sync_date:
            try:
                since_dt = parse_timestamp(last_sync_date)
                if since_dt:
                    notes_ref = notes_ref.where('syncedAt', '>', last_sync_date)
            except:
                return jsonify({'error': 'Invalid lastSyncDate format'}), 400
        
        notes = notes_ref.stream()
        
        notes_list = []
        current_timestamp = get_utc_timestamp()  # Current sync timestamp
        is_incremental_sync = last_sync_date is not None
        
        for note in notes:
            note_data = note.to_dict()
            note_data['uuid'] = note.id  # Use uuid field name to match Dart class
            
            # Filter out deleted notes for full sync only
            if not is_incremental_sync and note_data.get('isDeleted', False):
                continue
            
            # Remove syncedAt from response (keep isDeleted for client)
            if 'syncedAt' in note_data:
                note_data.pop('syncedAt')
                
            notes_list.append(note_data)
        
        # Sort by createdAt (newest first) 
        notes_list.sort(key=lambda x: x.get('createdAt', ''), reverse=True)
        
        response_data = {
            'notes': notes_list,
            'lastSyncDate': current_timestamp  # Client can use this for next sync
        }
        
        return jsonify(response_data), 200
        
    except Exception as e:
        return jsonify({'error': 'Server error'}), 500

@app.route('/notes', methods=['POST'])
@verify_firebase_token
def create_note():
    """Create a new note for the authenticated user with sync support"""
    if not db:
        return jsonify({'error': 'Database not initialized'}), 500
        
    try:
        # Get JSON data from request
        data = request.get_json()
        
        if not data:
            return jsonify({'error': 'Request body is required'}), 400
            
        # Validate required fields
        title = data.get('title', '').strip()
        content = data.get('content', '').strip()
        uuid = data.get('uuid', '').strip()
        
        if not title:
            return jsonify({'error': 'Title is required'}), 400
        if not uuid:
            return jsonify({'error': 'UUID is required'}), 400
            
        # Get timestamps from client (Dart DateTime fields)
        created_at = data.get('createdAt')
        updated_at = data.get('updatedAt')
        
        # Create syncedAt timestamp (backend creates this)
        synced_at = get_utc_timestamp()
        
        # Create note document
        note_data = {
            'uuid': uuid,  # Store UUID inside the document too
            'title': title,
            'content': content,
            'createdAt': created_at or synced_at,
            'updatedAt': updated_at or synced_at,
            'syncedAt': synced_at,
            'isDeleted': False
        }
        
        # Add to Firestore using UUID as document ID in user's subcollection
        note_ref = db.collection('users').document(request.user_id).collection('notes').document(uuid)
        note_ref.set(note_data)
        
        return jsonify({'message': 'Note created successfully'}), 201
        
    except Exception as e:
        return jsonify({'error': 'Server error'}), 500

@app.route('/notes/<note_id>', methods=['PUT'])
@verify_firebase_token
def update_note(note_id):
    """Update an existing note with conflict resolution (last-write-wins)"""
    if not db:
        return jsonify({'error': 'Database not initialized'}), 500
        
    try:
        # First, verify the note exists and belongs to the user (include deleted for conflict resolution)
        existing_note, error, status_code = get_user_note(note_id, request.user_id, include_deleted=True)
        if error:
            return jsonify(error), status_code
            
        # Get JSON data from request
        data = request.get_json()
        
        if not data:
            return jsonify({'error': 'Request body is required'}), 400
            
        # Get client timestamps
        client_updated_at = data.get('updatedAt')
        server_synced_at = existing_note.get('syncedAt')
        
        # Check if note should be updated based on sync logic
        should_update = should_update_note(client_updated_at, server_synced_at)
        
        # Validate update data
        update_data = {}
        if 'title' in data:
            title = data['title'].strip()
            if not title:
                return jsonify({'error': 'Title cannot be empty'}), 400
            update_data['title'] = title
            
        if 'content' in data:
            update_data['content'] = data['content'].strip()
            
        if not update_data:
            return jsonify({'error': 'At least title or content must be provided'}), 400
        
        # Only update if client data is newer
        if should_update:
            current_synced_at = get_utc_timestamp()
            
            # Add timestamps to update data
            update_data['updatedAt'] = client_updated_at or current_synced_at
            update_data['syncedAt'] = current_synced_at
            
            # Update the document in user's subcollection
            note_ref = db.collection('users').document(request.user_id).collection('notes').document(note_id)
            note_ref.update(update_data)
        
        # Always return success - client will get latest state during sync
        return jsonify({'message': 'Note update processed successfully'}), 200
        
    except Exception as e:
        pass
        return jsonify({'error': 'Server error'}), 500

@app.route('/notes/<note_id>', methods=['DELETE'])
@verify_firebase_token
def delete_note(note_id):
    """Soft delete a note with conflict resolution (only if it belongs to the authenticated user)"""
    if not db:
        return jsonify({'error': 'Database not initialized'}), 500
        
    try:
        # First, verify the note exists and belongs to the user
        existing_note, error, status_code = get_user_note(note_id, request.user_id, include_deleted=True)
        if error:
            return jsonify(error), status_code
            
        # Get client data (optional)
        try:
            data = request.get_json(silent=True) or {}
        except:
            data = {}
        client_updated_at = data.get('updatedAt')
        server_synced_at = existing_note.get('syncedAt')
        
        # Check if note should be updated based on sync logic
        should_update = should_update_note(client_updated_at, server_synced_at)
        
        # Only update if client data is newer
        if should_update:
            current_synced_at = get_utc_timestamp()
            
            # Prepare soft delete update
            update_data = {
                'isDeleted': True,
                'syncedAt': current_synced_at,
                'updatedAt': client_updated_at or current_synced_at
            }
            
            # Soft delete the document in user's subcollection
            note_ref = db.collection('users').document(request.user_id).collection('notes').document(note_id)
            note_ref.update(update_data)
        
        # Always return success - client will get latest state during sync
        return jsonify({'message': 'Note deletion processed successfully'}), 200
        
    except Exception as e:
        pass
        return jsonify({'error': 'Server error'}), 500

@app.route('/notes/<note_id>/enhance', methods=['POST'])
@verify_firebase_token
def enhance_note(note_id):
    """Enhance note content using OpenAI"""
    if not db:
        return jsonify({'error': 'Database not initialized'}), 500
        
    try:
        # Check if OpenAI API key is available
        api_key = os.getenv('OPENAI_API_KEY')
        if not api_key:
            return jsonify({'error': 'AI enhancement not available'}), 503
            
        # Verify the note exists and belongs to the user
        existing_note, error, status_code = get_user_note(note_id, request.user_id, include_deleted=False)
        if error:
            return jsonify(error), status_code
            
        # Get the note content
        content = existing_note.get('content', '').strip()
        title = existing_note.get('title', '').strip()
        
        if not content:
            return jsonify({'error': 'Note content is empty'}), 400
            
        # Create OpenAI client and enhance content
        import openai
        openai.api_key = api_key
        
        response = openai.ChatCompletion.create(
            model="gpt-3.5-turbo",
            messages=[{
                "role": "user",
                "content": f"Enhance this note content by fixing grammar, improving clarity, and making it more readable. Keep the same general length and meaning:\n\n{content}"
            }],
            max_tokens=1000,
            temperature=0.3
        )
        
        enhanced_content = response.choices[0].message.content.strip()
        
        # Prepare updated note data for response (NoteModel format)
        current_time = get_utc_timestamp()
        updated_note = {
            'uuid': note_id,
            'title': title,
            'content': enhanced_content,
            'createdAt': existing_note.get('createdAt'),
            'updatedAt': current_time
        }
        
        # Return response immediately to avoid client timeout
        response_data = updated_note.copy()
        
        # Update Firebase in background (after response sent)
        try:
            # Add syncedAt for Firebase storage
            firebase_update = {
                'content': enhanced_content,
                'updatedAt': current_time,
                'syncedAt': current_time
            }
            
            # Update the document in user's subcollection
            note_ref = db.collection('users').document(request.user_id).collection('notes').document(note_id)
            note_ref.update(firebase_update)
            
        except Exception as firebase_error:
            pass
            # Don't fail the response if Firebase update fails
        
        return jsonify(response_data), 200
        
    except Exception as e:
        pass
        return jsonify({'error': 'Enhancement failed'}), 500


# Error handlers
@app.errorhandler(404)
def not_found(error):
    return jsonify({'error': 'Endpoint not found'}), 404

@app.errorhandler(405)
def method_not_allowed(error):
    return jsonify({'error': 'Method not allowed'}), 405

@app.errorhandler(500)
def internal_error(error):
    return jsonify({'error': 'Internal server error'}), 500

if __name__ == '__main__':
    app.run(host='127.0.0.1', port=5001, debug=True)