package io.github.syncmaison.android;

import android.app.job.JobParameters;
import android.app.job.JobService;

/** Synchro en arrière-plan, toutes les 15 minutes environ (Android choisit le moment exact). */
public class ServiceSync extends JobService {
    @Override
    public boolean onStartJob(final JobParameters params) {
        T.init(this);
        new Thread(new Runnable() {
            @Override
            public void run() {
                Moteur.lancer(getApplicationContext());
                jobFinished(params, false);
            }
        }, "syncmaison").start();
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters params) {
        SyncDossier.arreter = true;  // on reprendra au prochain tour, sans rien perdre
        return true;
    }
}
