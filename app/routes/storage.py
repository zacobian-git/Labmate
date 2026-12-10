"""
app/routes/storage.py — API routes for file management.
"""
from flask import Blueprint, request, jsonify, g
from app.auth import login_required, current_user
from app.services.storage import StorageService
from app.billing.access import user_can_upload

storage_bp = Blueprint('storage', __name__, url_prefix='/api/storage')

@storage_bp.route('/upload', methods=['POST'])
@login_required
def upload_file():
    """
    Generic upload endpoint.
    Expects: 
    - file: The file to upload
    - type: 'avatars', 'logos', 'msds', or 'bills'
    - entity_id: (Optional) ID of the entity. Defaults to current user or org.
    """
    if 'file' not in request.files:
        return jsonify({'error': 'No file part'}), 400

    if not user_can_upload():
        return jsonify({'error': 'Your current plan does not include file uploads.'}), 403
    
    file = request.files['file']
    bucket_type = request.form.get('type')
    
    if not bucket_type or bucket_type not in {'avatars', 'logos', 'msds', 'bills'}:
        return jsonify({'error': 'Invalid bucket type'}), 400

    # Determine entity_id based on type
    # For security, we should verify that the user has permission to upload for this entity
    entity_id = request.form.get('entity_id')
    
    if bucket_type == 'avatars':
        # Users can only upload their own avatar
        target_id = str(current_user.id)
        allowed_exts = {'png', 'jpg', 'jpeg', 'gif'}
    elif bucket_type == 'logos':
        # Only admins can upload org logos
        if current_user.role != 'admin':
            return jsonify({'error': 'Unauthorized'}), 403
        target_id = str(g.org.id)
        allowed_exts = {'png', 'jpg', 'jpeg', 'webp', 'gif', 'svg'}   # = the logos bucket MIME types
    elif bucket_type in ['msds', 'bills']:
        # Must belong to an org
        if not g.org:
            return jsonify({'error': 'No organization context'}), 400
        target_id = str(g.org.id)
        allowed_exts = {'pdf', 'doc', 'docx', 'jpg', 'jpeg', 'png'}   # = the msds / bills bucket MIME types
    else:
        return jsonify({'error': 'Unknown bucket type'}), 400

    # Validation
    if not StorageService.validate_file(file, allowed_exts):
        return jsonify({'error': StorageService.upload_problem(file, bucket_type)
                                 or 'This file type is not accepted here.'}), 400

    # Upload
    path = StorageService.upload_file(file, bucket_type, target_id)
    if not path:
        return jsonify({'error': 'Upload failed'}), 500

    return jsonify({
        'message': 'File uploaded successfully',
        'path': path,
        'bucket': bucket_type
    }), 201

@storage_bp.route('/url', methods=['GET'])
@login_required
def get_file_url():
    """
    Get a URL for a file path.
    Query params: bucket, path
    """
    bucket_type = request.args.get('bucket')
    path = request.args.get('path')
    
    if not bucket_type or not path:
        return jsonify({'error': 'Missing bucket or path'}), 400
    if bucket_type not in {'avatars', 'logos', 'msds', 'bills'}:
        return jsonify({'error': 'Invalid bucket type'}), 400
        
    # Check permissions (basic check: if private, must be in same org)
    # This is a simplified check; in production, you'd check if the path matches the org_id
    if bucket_type in ['msds', 'bills']:
        org_prefix = f"{bucket_type}/{g.org.id}/"
        if not path.startswith(org_prefix):
            return jsonify({'error': 'Unauthorized access to this file'}), 403

    url = StorageService.get_url(bucket_type, path)
    if not url:
        return jsonify({'error': 'Could not generate URL'}), 404
        
    return jsonify({'url': url})

@storage_bp.route('/delete', methods=['DELETE'])
@login_required
def delete_file():
    """
    Delete a file.
    Expects: bucket, path
    """
    data = request.get_json()
    bucket_type = data.get('bucket')
    path = data.get('path')
    
    if not bucket_type or not path:
        return jsonify({'error': 'Missing bucket or path'}), 400
    if bucket_type not in {'avatars', 'logos', 'msds', 'bills'}:
        return jsonify({'error': 'Invalid bucket type'}), 400
        
    # Permission check
    if bucket_type == 'avatars':
        if not path.startswith(f"avatars/{current_user.id}/"):
            return jsonify({'error': 'Unauthorized'}), 403
    elif bucket_type in ['logos', 'msds', 'bills']:
        if current_user.role != 'admin' or not path.startswith(f"{bucket_type}/{g.org.id}/"):
            return jsonify({'error': 'Unauthorized'}), 403

    success = StorageService.delete_file(bucket_type, path)
    if not success:
        return jsonify({'error': 'Delete failed'}), 500
        
    return jsonify({'message': 'File deleted successfully'})
