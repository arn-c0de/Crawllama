"""Static platform data for social-media username discovery.

``SOCIAL_PLATFORMS`` maps a platform key to its profile URL pattern, the
mirror URLs to probe, username format and profile-field extraction regexes.
``USERNAME_VARIATIONS`` lists templates for common username variants.
"""

# Extended social media platforms with multiple check URLs
SOCIAL_PLATFORMS = {
    'twitter': {
        'url_pattern': 'https://twitter.com/{username}',
        'check_urls': [
            'https://twitter.com/{username}',
            'https://x.com/{username}',
            'https://nitter.net/{username}'
        ],
        'indicators': ['twitter.com', 'x.com', '@'],
        'username_pattern': r'^[A-Za-z0-9_]{1,15}$',
        'extract_patterns': {
            'display_name': r'<title>([^(]+)\(@[^)]+\)',
            'followers': r'(\d+(?:,\d+)*)\s+Followers',
            'bio': r'<meta name="description" content="([^"]*)"'
        }
    },
    'instagram': {
        'url_pattern': 'https://instagram.com/{username}',
        'check_urls': [
            'https://instagram.com/{username}',
            'https://www.instagram.com/{username}',
            'https://picuki.com/profile/{username}',
            'https://imginn.com/{username}'
        ],
        'indicators': ['instagram.com', 'ig:', 'insta:'],
        'username_pattern': r'^[A-Za-z0-9_.]{1,30}$',
        'extract_patterns': {
            'display_name': r'"full_name":"([^"]*)"',
            'followers': r'"edge_followed_by":{"count":(\d+)',
            'bio': r'"biography":"([^"]*)"',
            'verified': r'"is_verified":true'
        }
    },
    'linkedin': {
        'url_pattern': 'https://linkedin.com/in/{username}',
        'check_urls': [
            'https://linkedin.com/in/{username}',
            'https://www.linkedin.com/in/{username}',
            'https://de.linkedin.com/in/{username}'
        ],
        'indicators': ['linkedin.com', 'li:'],
        'username_pattern': r'^[A-Za-z0-9\-]{3,100}$',
        'extract_patterns': {
            'display_name': r'<title>([^|]+) \|',
            'title': r'"headline":"([^"]*)"',
            'location': r'"geoLocationName":"([^"]*)"'
        }
    },
    'facebook': {
        'url_pattern': 'https://facebook.com/{username}',
        'check_urls': [
            'https://facebook.com/{username}',
            'https://www.facebook.com/{username}',
            'https://m.facebook.com/{username}'
        ],
        'indicators': ['facebook.com', 'fb:'],
        'username_pattern': r'^[A-Za-z0-9.]{5,50}$',
        'extract_patterns': {
            'display_name': r'<title>([^|]+)</title>',
            'about': r'"about":"([^"]*)"'
        }
    },
    'github': {
        'url_pattern': 'https://github.com/{username}',
        'check_urls': [
            'https://github.com/{username}',
            'https://api.github.com/users/{username}'
        ],
        'indicators': ['github.com', 'gh:'],
        'username_pattern': r'^[A-Za-z0-9\-]{1,39}$',
        'extract_patterns': {
            'display_name': r'"name":"([^"]*)"',
            'bio': r'"bio":"([^"]*)"',
            'location': r'"location":"([^"]*)"',
            'followers': r'"followers":(\d+)',
            'repos': r'"public_repos":(\d+)'
        }
    },
    'reddit': {
        'url_pattern': 'https://reddit.com/u/{username}',
        'check_urls': [
            'https://reddit.com/u/{username}',
            'https://www.reddit.com/user/{username}',
            'https://old.reddit.com/user/{username}'
        ],
        'indicators': ['reddit.com', 'u/', '/u/'],
        'username_pattern': r'^[A-Za-z0-9_\-]{3,20}$',
        'extract_patterns': {
            'karma': r'"total_karma":(\d+)',
            'created': r'"created_utc":(\d+)',
            'verified': r'"is_gold":true'
        }
    },
    'youtube': {
        'url_pattern': 'https://youtube.com/c/{username}',
        'check_urls': [
            'https://youtube.com/c/{username}',
            'https://youtube.com/@{username}',
            'https://www.youtube.com/c/{username}',
            'https://www.youtube.com/@{username}'
        ],
        'indicators': ['youtube.com', 'yt:'],
        'username_pattern': r'^[A-Za-z0-9_\-]{1,100}$',
        'extract_patterns': {
            'display_name': r'"title":"([^"]*)"',
            'subscribers': r'"subscriberCountText".*?"simpleText":"([^"]*)"',
            'videos': r'"videoCountText".*?"simpleText":"([^"]*)"'
        }
    },
    'tiktok': {
        'url_pattern': 'https://tiktok.com/@{username}',
        'check_urls': [
            'https://tiktok.com/@{username}',
            'https://www.tiktok.com/@{username}'
        ],
        'indicators': ['tiktok.com', 'tt:', '@'],
        'username_pattern': r'^[A-Za-z0-9_.]{1,24}$',
        'extract_patterns': {
            'display_name': r'"nickname":"([^"]*)"',
            'followers': r'"followerCount":(\d+)',
            'bio': r'"signature":"([^"]*)"'
        }
    },
    'twitch': {
        'url_pattern': 'https://twitch.tv/{username}',
        'check_urls': [
            'https://twitch.tv/{username}',
            'https://www.twitch.tv/{username}'
        ],
        'indicators': ['twitch.tv'],
        'username_pattern': r'^[A-Za-z0-9_]{4,25}$',
        'extract_patterns': {
            'display_name': r'"displayName":"([^"]*)"',
            'followers': r'"followers":{"totalCount":(\d+)'
        }
    },
    'telegram': {
        'url_pattern': 'https://t.me/{username}',
        'check_urls': [
            'https://t.me/{username}',
            'https://telegram.me/{username}'
        ],
        'indicators': ['t.me', 'telegram.me'],
        'username_pattern': r'^[A-Za-z0-9_]{5,32}$',
        'extract_patterns': {
            'display_name': r'<div class="tgme_page_title"[^>]*>([^<]+)',
            'description': r'<div class="tgme_page_description"[^>]*>([^<]+)'
        }
    },
    'discord': {
        'url_pattern': 'https://discord.com/users/{username}',
        'check_urls': [
            'https://discord.com/users/{username}',
            'https://discordapp.com/users/{username}'
        ],
        'indicators': ['discord.com', 'discordapp.com'],
        'username_pattern': r'^[A-Za-z0-9_]{2,32}$',
        'extract_patterns': {}
    },
    'pinterest': {
        'url_pattern': 'https://pinterest.com/{username}',
        'check_urls': [
            'https://pinterest.com/{username}',
            'https://www.pinterest.com/{username}',
            'https://de.pinterest.com/{username}'
        ],
        'indicators': ['pinterest.com'],
        'username_pattern': r'^[A-Za-z0-9_]{3,30}$',
        'extract_patterns': {
            'display_name': r'"fullName":"([^"]*)"',
            'followers': r'"followerCount":(\d+)'
        }
    }
}

# Common username variations
USERNAME_VARIATIONS = [
    '{username}',
    '{username}_{year}',
    '{username}{year}',
    '{username}_official',
    '{username}.official',
    'official_{username}',
    '{username}_real',
    'real_{username}',
    '{username}123',
    '{username}_1',
]
