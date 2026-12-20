package io.github.syncmaison.android;

/** Pour les tests : baisse le coût de scrypt (comme coffre.SCRYPT côté PC). */
public final class OutilCoffreAcces {
    public static void n(int n) {
        Coffre.scryptN = n;
    }
}
