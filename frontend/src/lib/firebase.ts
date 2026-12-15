// Firebase (compat mode) initialization. Compat shape chosen so migrated
// call sites that used `window.firebaseAuth.currentUser.getIdToken()` keep
// working without a per-call rewrite.

import firebase from 'firebase/compat/app';
import 'firebase/compat/auth';
import { FIREBASE_CONFIG } from '../config';

let firebaseAuth: firebase.auth.Auth | null = null;

try {
    if (!firebase.apps.length) {
        firebase.initializeApp(FIREBASE_CONFIG);
    }
    firebaseAuth = firebase.auth();
    firebaseAuth
        .setPersistence(firebase.auth.Auth.Persistence.LOCAL)
        .catch((err) => {
            console.error('Firebase auth persistence failed:', err);
        });
} catch (err) {
    console.error('Firebase init failed:', err);
    firebaseAuth = null;
}

export { firebase, firebaseAuth };
export type FirebaseAuth = firebase.auth.Auth;
export type FirebaseUser = firebase.User;
